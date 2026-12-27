package com.printbridge.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * PrintBridge 局域网 HTTP API 客户端（纯 HttpURLConnection，无第三方网络库）。
 * 所有方法都是阻塞调用，必须在后台线程执行。
 */
public final class ApiClient {
    public static final int CONNECT_TIMEOUT_MS = 5000;
    public static final int DEFAULT_READ_TIMEOUT_MS = 10000;
    public static final int PRINT_READ_TIMEOUT_MS = 60000;
    public static final long MAX_UPLOAD_BYTES = 100L * 1024 * 1024;
    /** 上传时连续这么久写不进任何数据，就认为电脑端已无响应（提前拒绝/断网/卡死），主动断开并报错。 */
    public static final long UPLOAD_STALL_TIMEOUT_MS = 15000;

    /** 电脑端返回的业务错误（status 为 HTTP 状态码；0 表示返回内容异常）。 */
    public static final class ApiException extends Exception {
        public final int status;

        public ApiException(int status, String message) {
            super(message);
            this.status = status;
        }

        public boolean isAuth() {
            return status == 401;
        }
    }

    /** 用户主动取消上传（继承 IOException，便于沿调用链透传）。 */
    public static final class CancelledException extends IOException {
        public CancelledException() {
            super("已取消上传");
        }
    }

    public interface StreamOpener {
        InputStream open() throws IOException;
    }

    public interface ProgressListener {
        void onProgress(long sent, long total);
    }

    public static final class PingInfo {
        public String service = "";
        public String version = "";
        public String name = "";
        public int httpPort = 8765;
        public boolean pairRequired = true;
    }

    public static final class Printer {
        public String name = "";
        public boolean isDefault = false;
        public String status = "";
    }

    public static final class PrintersResult {
        public String defaultPrinter = "";
        public final List<Printer> printers = new ArrayList<>();
    }

    public static final class PrintResult {
        public String taskId = "";
        public String filename = "";
        public String printer = "";
        public String message = "";
        public int copies = 1;
    }

    public static final class Job {
        public String taskId = "";
        public String filename = "";
        public String printer = "";
        public String result = "";
        public String time = "";
        public int copies = 1;
        public boolean ok = false;
    }

    private final String host;
    private final int port;
    /** 当前正在上传文件的连接，用于「取消上传」时立即断开（唤醒阻塞在写数据上的线程）。 */
    private volatile HttpURLConnection activeUpload;

    public ApiClient(String host, int port) {
        this.host = host;
        this.port = port;
    }

    /** 立即中断正在进行的上传（取消按钮用）。 */
    public void abortUpload() {
        HttpURLConnection c = activeUpload;
        if (c != null) {
            try {
                c.disconnect();
            } catch (Exception ignored) {
            }
        }
    }

    public String host() {
        return host;
    }

    public int port() {
        return port;
    }

    public String address() {
        return host + ":" + port;
    }

    private HttpURLConnection open(String method, String path, int readTimeout) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL("http://" + host + ":" + port + path).openConnection();
        c.setRequestMethod(method);
        c.setConnectTimeout(CONNECT_TIMEOUT_MS);
        c.setReadTimeout(readTimeout);
        c.setUseCaches(false);
        c.setInstanceFollowRedirects(false);
        c.setRequestProperty("Accept", "application/json");
        c.setRequestProperty("Connection", "close");
        return c;
    }

    // ------------------------------------------------------------- 底层工具
    private static String readAll(InputStream in) throws IOException {
        if (in == null) {
            return "";
        }
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) != -1) {
            bos.write(buf, 0, n);
        }
        return new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    private static void closeQuietly(InputStream in) {
        if (in != null) {
            try {
                in.close();
            } catch (IOException ignored) {
            }
        }
    }

    public static String encodeHeader(String value) {
        try {
            return URLEncoder.encode(value == null ? "" : value, "UTF-8").replace("+", "%20");
        } catch (Exception e) {
            return value == null ? "" : value;
        }
    }

    private static ApiException errorFrom(int status, String body) {
        String msg = "";
        if (body != null && body.trim().startsWith("{")) {
            try {
                msg = new JSONObject(body).optString("error", "");
            } catch (Exception ignored) {
            }
        }
        if (msg == null || msg.trim().isEmpty()) {
            msg = "电脑端返回错误（HTTP " + status + "）";
        }
        return new ApiException(status, msg.trim());
    }

    private static JSONObject parseObject(String body, String what) throws ApiException {
        try {
            return new JSONObject(body == null ? "" : body);
        } catch (Exception e) {
            throw new ApiException(0, "电脑端返回的数据格式异常（" + what + "），请确认该地址是 PrintBridge 电脑端服务");
        }
    }

    /** 发送已配置好的请求并读取响应；非 2xx 转成 ApiException（携带电脑端中文 error）。 */
    private static String exec(HttpURLConnection c) throws IOException, ApiException {
        int status;
        try {
            status = c.getResponseCode();
        } catch (IOException e) {
            c.disconnect();
            throw e;
        }
        InputStream in = null;
        String body;
        try {
            in = (status >= 200 && status < 300) ? c.getInputStream() : c.getErrorStream();
            body = readAll(in);
        } finally {
            closeQuietly(in);
            c.disconnect();
        }
        if (status >= 200 && status < 300) {
            return body;
        }
        throw errorFrom(status, body);
    }

    /** 写请求体过程中连接被服务端提前拒绝时，尽量把服务端的中文错误读出来。 */
    private static ApiException tryError(HttpURLConnection c) {
        try {
            int status = c.getResponseCode();
            if (status >= 400) {
                String body = readAll(c.getErrorStream());
                c.disconnect();
                return errorFrom(status, body);
            }
        } catch (Exception ignored) {
        }
        return null;
    }

    // ------------------------------------------------------------- 接口实现
    public PingInfo ping() throws IOException, ApiException {
        HttpURLConnection c = open("GET", "/api/ping", DEFAULT_READ_TIMEOUT_MS);
        JSONObject o = parseObject(exec(c), "ping");
        PingInfo info = new PingInfo();
        info.service = o.optString("service", "");
        info.version = o.optString("version", "");
        info.name = o.optString("name", "");
        info.httpPort = o.optInt("http_port", port);
        info.pairRequired = o.optBoolean("pair_required", true);
        if (!"PrintBridge".equals(info.service)) {
            throw new ApiException(0, "该地址不是 PrintBridge 电脑端服务，请检查电脑 IP 和端口是否正确");
        }
        return info;
    }

    public String pair(String code, String device) throws IOException, ApiException {
        HttpURLConnection c = open("POST", "/api/pair", DEFAULT_READ_TIMEOUT_MS);
        c.setDoOutput(true);
        c.setRequestProperty("Content-Type", "application/json; charset=utf-8");
        JSONObject req = new JSONObject();
        try {
            req.put("code", code == null ? "" : code.trim());
            req.put("device", device == null ? "" : device);
        } catch (Exception ignored) {
        }
        byte[] payload = req.toString().getBytes(StandardCharsets.UTF_8);
        c.setFixedLengthStreamingMode(payload.length);
        try {
            OutputStream os = c.getOutputStream();
            os.write(payload);
            os.flush();
            os.close();
        } catch (IOException e) {
            ApiException mapped = tryError(c);
            if (mapped != null) {
                throw mapped;
            }
            c.disconnect();
            throw e;
        }
        JSONObject o = parseObject(exec(c), "pair");
        String token = o.optString("token", "");
        if (token.isEmpty()) {
            throw new ApiException(0, "电脑端未返回配对令牌，请重试");
        }
        return token;
    }

    public PrintersResult getPrinters(String token) throws IOException, ApiException {
        return getPrinters(token, false);
    }

    /**
     * @param fresh true 时要求电脑端跳过几秒钟的打印机列表缓存重新枚举（上传前校验目标打印机用）
     */
    public PrintersResult getPrinters(String token, boolean fresh) throws IOException, ApiException {
        HttpURLConnection c = open("GET", "/api/printers" + (fresh ? "?fresh=1" : ""), DEFAULT_READ_TIMEOUT_MS);
        c.setRequestProperty("X-Token", token == null ? "" : token);
        JSONObject o = parseObject(exec(c), "printers");
        PrintersResult r = new PrintersResult();
        r.defaultPrinter = o.optString("default_printer", "");
        JSONArray arr = o.optJSONArray("printers");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject p = arr.optJSONObject(i);
                if (p == null) {
                    continue;
                }
                Printer pr = new Printer();
                pr.name = p.optString("name", "");
                pr.isDefault = p.optBoolean("default", false);
                pr.status = p.optString("status", "");
                if (!pr.name.isEmpty()) {
                    r.printers.add(pr);
                }
            }
        }
        return r;
    }

    public List<Job> getJobs(String token) throws IOException, ApiException {
        HttpURLConnection c = open("GET", "/api/jobs", DEFAULT_READ_TIMEOUT_MS);
        c.setRequestProperty("X-Token", token == null ? "" : token);
        JSONObject o = parseObject(exec(c), "jobs");
        List<Job> jobs = new ArrayList<>();
        JSONArray arr = o.optJSONArray("jobs");
        if (arr != null) {
            for (int i = 0; i < arr.length(); i++) {
                JSONObject j = arr.optJSONObject(i);
                if (j == null) {
                    continue;
                }
                Job job = new Job();
                job.taskId = j.optString("task_id", "");
                job.filename = j.optString("filename", "");
                job.printer = j.optString("printer", "");
                job.copies = j.optInt("copies", 1);
                job.time = j.optString("time", "");
                job.ok = j.optBoolean("ok", false);
                job.result = j.optString("result", "");
                jobs.add(job);
            }
        }
        return jobs;
    }

    /**
     * 上传并打印一个文件。请求体是文件原始字节（流式写入，不整体读进内存）。
     * 可通过 cancel 取消；totalSize 必须准确（未知大小时由调用方先落临时文件）。
     * 上传期间有看门狗：连续 UPLOAD_STALL_TIMEOUT_MS 写不进数据（电脑端提前拒绝/断网/卡死）时主动断开连接并报错，
     * 不会无限期停在「上传中 0%」。
     */
    public PrintResult printFile(String token, String fileName, String printer, int copies,
                                 StreamOpener opener, long totalSize, ProgressListener listener,
                                 AtomicBoolean cancel) throws IOException, ApiException, CancelledException {
        HttpURLConnection c = open("POST", "/api/print", PRINT_READ_TIMEOUT_MS);
        c.setDoOutput(true);
        c.setRequestProperty("X-Token", token == null ? "" : token);
        c.setRequestProperty("X-File-Name", encodeHeader(fileName));
        if (printer != null && !printer.isEmpty()) {
            c.setRequestProperty("X-Printer", encodeHeader(printer));
        }
        c.setRequestProperty("X-Copies", String.valueOf(copies));
        c.setRequestProperty("Content-Type", "application/octet-stream");
        c.setFixedLengthStreamingMode(totalSize);
        activeUpload = c;

        final long[] lastWrite = {System.currentTimeMillis()};
        final AtomicBoolean bodyDone = new AtomicBoolean(false);
        final AtomicBoolean stalled = new AtomicBoolean(false);
        Thread watchdog = new Thread(() -> {
            while (!bodyDone.get()) {
                try {
                    Thread.sleep(500);
                } catch (InterruptedException ie) {
                    return;
                }
                if (!bodyDone.get() && System.currentTimeMillis() - lastWrite[0] > UPLOAD_STALL_TIMEOUT_MS) {
                    stalled.set(true);
                    try {
                        c.disconnect();
                    } catch (Exception ignored) {
                    }
                    return;
                }
            }
        }, "pb-upload-watchdog");
        watchdog.setDaemon(true);
        watchdog.start();

        InputStream in = null;
        try {
            in = new BufferedInputStream(opener.open(), 64 * 1024);
            OutputStream out = c.getOutputStream();
            byte[] buf = new byte[64 * 1024];
            long sent = 0;
            long lastReport = 0;
            int n;
            while ((n = in.read(buf)) != -1) {
                if (cancel != null && cancel.get()) {
                    throw new CancelledException();
                }
                out.write(buf, 0, n);
                lastWrite[0] = System.currentTimeMillis();
                sent += n;
                if (sent > totalSize) {
                    throw new IOException("文件内容比预期更长，已中止上传");
                }
                long now = System.currentTimeMillis();
                if (listener != null && (now - lastReport >= 120 || sent >= totalSize)) {
                    lastReport = now;
                    listener.onProgress(sent, totalSize);
                }
            }
            if (cancel != null && cancel.get()) {
                throw new CancelledException();
            }
            if (sent != totalSize) {
                throw new IOException("文件读取不完整（预期 " + totalSize + " 字节，实际 " + sent + " 字节），可能文件已被移动或修改");
            }
            out.flush();
            out.close();
        } catch (CancelledException ce) {
            c.disconnect();
            throw ce;
        } catch (IOException e) {
            if (cancel != null && cancel.get()) {
                // 用户点了「取消上传」，abortUpload() 或取消标记导致写数据被中断
                c.disconnect();
                throw new CancelledException();
            }
            ApiException mapped = tryError(c);
            if (mapped != null) {
                throw mapped;
            }
            c.disconnect();
            if (stalled.get()) {
                throw new ApiException(0, "上传被中断：电脑端超过 " + (UPLOAD_STALL_TIMEOUT_MS / 1000)
                        + " 秒没有接收文件数据（可能电脑端拒绝了本次打印或目标打印机已不存在）。请查看电脑端 PrintBridge 窗口的提示，点击「刷新」确认打印机后重试");
            }
            throw e;
        } finally {
            bodyDone.set(true);
            watchdog.interrupt();
            closeQuietly(in);
            if (activeUpload == c) {
                activeUpload = null;
            }
        }

        JSONObject o = parseObject(exec(c), "print");
        PrintResult r = new PrintResult();
        r.taskId = o.optString("taskId", "");
        r.filename = o.optString("filename", fileName);
        r.printer = o.optString("printer", printer);
        r.copies = o.optInt("copies", copies);
        r.message = o.optString("message", "已提交打印队列");
        return r;
    }
}
