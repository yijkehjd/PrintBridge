package com.printbridge.app;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.provider.OpenableColumns;
import android.text.InputFilter;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.ConnectException;
import java.net.NoRouteToHostException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * 打印助手主界面（单页完成发现/连接/配对/选文件/打印设置/上传/记录查看）。
 * 所有网络操作都在后台线程池执行，结果通过主线程 Handler 回传，避免阻塞 UI 与 ANR。
 */
public class MainActivity extends Activity {
    private static final int REQ_PICK = 1001;
    private static final int REQ_QR = 1002;

    private static final int STATE_PENDING = 0;
    private static final int STATE_UPLOADING = 1;
    private static final int STATE_SUCCESS = 2;
    private static final int STATE_FAILED = 3;
    private static final int STATE_CANCELED = 4;

    private static final String FILE_HINT_EMPTY =
            "尚未选择文件。支持 PDF、JPG/JPEG/PNG/BMP/WEBP、DOC/DOCX、XLS/XLSX、TXT，可多选，单个文件不超过 100MB。";

    private static final String[] MIME_TYPES = {
            "application/pdf",
            "image/*",
            "application/msword",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.ms-excel",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "text/plain",
            "application/octet-stream"
    };

    private static final Set<String> SUPPORTED_EXTS = new HashSet<>(Arrays.asList(
            ".pdf", ".jpg", ".jpeg", ".png", ".bmp", ".webp",
            ".doc", ".docx", ".xls", ".xlsx", ".txt"
    ));

    private static final class FileItem {
        Uri uri;
        String name;
        long size;
        int state = STATE_PENDING;
        String statusText = "待打印";
        int statusColor = Ui.MUTED;
        TextView statusView;
    }

    private interface AuthedCall<T> {
        T run(String token) throws IOException, ApiClient.ApiException;
    }

    // ----- 基础
    private Prefs prefs;
    private ExecutorService executor;
    private Handler ui;
    private String deviceName = "Android";

    // ----- 连接状态
    private volatile ApiClient api;
    private volatile boolean paired = false;
    private String targetHost = "";
    private int targetPort = 8765;
    private boolean discovering = false;
    private boolean printing = false;
    private final AtomicBoolean cancelFlag = new AtomicBoolean(false);

    private final List<Discovery.Device> devices = new ArrayList<>();
    private final List<FileItem> files = new ArrayList<>();
    private final List<ApiClient.Printer> printers = new ArrayList<>();
    private String defaultPrinter = "";
    private ArrayAdapter<String> printerAdapter;

    // ----- 控件
    private Button btnDiscover;
    private TextView tvDiscoverHint;
    private LinearLayout llDevices;
    private EditText etAddress;
    private Button btnConnect;
    private TextView tvConnStatus;
    private LinearLayout pairPanel;
    private TextView tvPairHint;
    private EditText etCode;
    private Button btnPair;
    private Button btnScan;
    private Spinner spPrinter;
    private Button btnRefreshPrinters;
    private TextView tvPrinterHint;
    private Spinner spCopies;
    private Button btnPick;
    private Button btnClear;
    private TextView tvFileHint;
    private LinearLayout llFiles;
    private ProgressBar progressBar;
    private TextView tvProgress;
    private Button btnPrint;
    private Button btnCancel;
    private Button btnRefreshJobs;
    private LinearLayout llJobs;

    // ===================================================================== 生命周期
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = new Prefs(this);
        executor = Executors.newCachedThreadPool();
        ui = new Handler(Looper.getMainLooper());
        deviceName = (Build.MANUFACTURER + " " + Build.MODEL).trim();
        buildUi();

        if (prefs.hasSession()) {
            targetHost = prefs.host();
            targetPort = prefs.port();
            etAddress.setText(targetHost + ":" + targetPort);
            tvConnStatus.setTextColor(Ui.MUTED);
            tvConnStatus.setText("正在连接上次使用的电脑 " + targetHost + ":" + targetPort + " …");
            doConnect(targetHost, targetPort);
        } else {
            tvConnStatus.setTextColor(Ui.MUTED);
            tvConnStatus.setText("尚未连接电脑：等待自动发现，或手动填写电脑 IP:端口");
        }
        renderJobsHint("连接电脑并配对后，这里显示电脑端最近 20 条打印记录");
        startDiscovery();
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        if (executor != null) {
            executor.shutdownNow();
        }
        if (ui != null) {
            ui.removeCallbacksAndMessages(null);
        }
    }

    // ===================================================================== 界面构建
    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Ui.BG);

        // 顶部标题栏
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.VERTICAL);
        header.setBackgroundColor(Ui.PRIMARY);
        header.setPadding(Ui.dp(this, 18), Ui.dp(this, 14), Ui.dp(this, 18), Ui.dp(this, 14));
        header.addView(Ui.text(this, "🖨  打印助手", 21, Color.WHITE, true));
        TextView sub = Ui.text(this, "局域网直连电脑打印 · 不经过外网、无需账号", 12, Color.parseColor("#DBEAFE"), false);
        sub.setPadding(0, Ui.dp(this, 3), 0, 0);
        header.addView(sub);
        root.addView(header);

        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(Ui.dp(this, 14), Ui.dp(this, 14), Ui.dp(this, 14), Ui.dp(this, 24));
        scroll.addView(content);
        root.addView(scroll);
        setContentView(root);

        buildConnectCard(content);
        buildSettingsCard(content);
        buildFilesCard(content);
        buildJobsCard(content);
    }

    private LinearLayout addCard(LinearLayout parent, String title, String subtitle) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(Ui.roundRect(Ui.CARD, Ui.dp(this, 14), Ui.dp(this, 1), Ui.LINE));
        card.setPadding(Ui.dp(this, 14), Ui.dp(this, 12), Ui.dp(this, 14), Ui.dp(this, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(this, 12);
        card.setLayoutParams(lp);
        card.addView(Ui.text(this, title, 15, Ui.TEXT, true));
        if (subtitle != null && !subtitle.isEmpty()) {
            TextView s = Ui.text(this, subtitle, 12, Ui.MUTED, false);
            s.setPadding(0, Ui.dp(this, 3), 0, Ui.dp(this, 4));
            card.addView(s);
        }
        parent.addView(card);
        return card;
    }

    private LinearLayout hrow() {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = Ui.dp(this, 8);
        row.setLayoutParams(lp);
        return row;
    }

    private LinearLayout.LayoutParams weight1(int rightMarginDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        lp.rightMargin = Ui.dp(this, rightMarginDp);
        return lp;
    }

    private void buildConnectCard(LinearLayout content) {
        LinearLayout card = addCard(content, "① 连接电脑", "手机与电脑需连接同一 WiFi / 局域网");

        btnDiscover = Ui.button(this, "搜索同一 WiFi 下的电脑", false);
        btnDiscover.setOnClickListener(v -> startDiscovery());
        LinearLayout row1 = hrow();
        row1.addView(btnDiscover);
        card.addView(row1);

        tvDiscoverHint = Ui.text(this, "", 12, Ui.MUTED, false);
        tvDiscoverHint.setPadding(0, Ui.dp(this, 6), 0, 0);
        card.addView(tvDiscoverHint);

        llDevices = new LinearLayout(this);
        llDevices.setOrientation(LinearLayout.VERTICAL);
        llDevices.setPadding(0, Ui.dp(this, 6), 0, 0);
        card.addView(llDevices);

        etAddress = new EditText(this);
        etAddress.setHint("电脑 IP:端口，如 192.168.1.10:8765");
        etAddress.setTextSize(14);
        etAddress.setTextColor(Ui.TEXT);
        etAddress.setHintTextColor(Color.parseColor("#9CA3AF"));
        etAddress.setSingleLine(true);
        etAddress.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        etAddress.setBackground(Ui.roundRect(Color.WHITE, Ui.dp(this, 9), Ui.dp(this, 1), Ui.LINE));
        etAddress.setPadding(Ui.dp(this, 12), Ui.dp(this, 9), Ui.dp(this, 12), Ui.dp(this, 9));
        btnConnect = Ui.button(this, "连接", true);
        btnConnect.setOnClickListener(v -> onConnectClicked());
        LinearLayout row2 = hrow();
        row2.addView(etAddress, weight1(8));
        row2.addView(btnConnect);
        card.addView(row2);

        tvConnStatus = Ui.text(this, "", 13, Ui.MUTED, false);
        tvConnStatus.setPadding(0, Ui.dp(this, 10), 0, 0);
        card.addView(tvConnStatus);

        // 配对区（需要输入配对码时才显示）
        pairPanel = new LinearLayout(this);
        pairPanel.setOrientation(LinearLayout.VERTICAL);
        pairPanel.setVisibility(View.GONE);
        tvPairHint = Ui.text(this, "", 12, Ui.WARN, false);
        tvPairHint.setPadding(0, Ui.dp(this, 8), 0, 0);
        pairPanel.addView(tvPairHint);

        etCode = new EditText(this);
        etCode.setHint("6 位配对码");
        etCode.setTextSize(18);
        etCode.setTextColor(Ui.TEXT);
        etCode.setHintTextColor(Color.parseColor("#9CA3AF"));
        etCode.setSingleLine(true);
        etCode.setGravity(Gravity.CENTER);
        etCode.setInputType(InputType.TYPE_CLASS_NUMBER);
        etCode.setFilters(new InputFilter[]{new InputFilter.LengthFilter(6)});
        etCode.setBackground(Ui.roundRect(Color.WHITE, Ui.dp(this, 9), Ui.dp(this, 1), Ui.LINE));
        etCode.setPadding(Ui.dp(this, 10), Ui.dp(this, 8), Ui.dp(this, 10), Ui.dp(this, 8));
        btnPair = Ui.button(this, "配对", true);
        btnPair.setOnClickListener(v -> doPair(etCode.getText().toString()));
        btnScan = Ui.button(this, "扫码", false);
        btnScan.setOnClickListener(v -> scanQr());
        LinearLayout row3 = hrow();
        row3.addView(etCode, weight1(8));
        row3.addView(btnPair);
        LinearLayout.LayoutParams scanLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        scanLp.leftMargin = Ui.dp(this, 6);
        row3.addView(btnScan, scanLp);
        pairPanel.addView(row3);

        TextView scanHint = Ui.text(this, "提示：点击“扫码”拍摄电脑端窗口右下角的二维码，可一次完成地址+配对码填写（需电脑端与手机端为 1.0.0 及以上版本）。", 11, Ui.MUTED, false);
        scanHint.setPadding(0, Ui.dp(this, 6), 0, 0);
        pairPanel.addView(scanHint);
        card.addView(pairPanel);
    }

    private void buildSettingsCard(LinearLayout content) {
        LinearLayout card = addCard(content, "② 打印设置", "份数、纸张、双面沿用电脑端打印机默认设置");

        TextView lblPrinter = Ui.text(this, "打印机", 13, Ui.TEXT, false);
        card.addView(lblPrinter);

        spPrinter = new Spinner(this);
        spPrinter.setBackground(Ui.roundRect(Color.WHITE, Ui.dp(this, 9), Ui.dp(this, 1), Ui.LINE));
        printerAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, new ArrayList<String>());
        printerAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spPrinter.setAdapter(printerAdapter);
        spPrinter.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                if (position >= 0 && position < printers.size()) {
                    prefs.savePrinter(printers.get(position).name);
                }
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {
            }
        });
        btnRefreshPrinters = Ui.button(this, "刷新", false);
        btnRefreshPrinters.setOnClickListener(v -> refreshPrinters(true));
        LinearLayout rowP = hrow();
        rowP.addView(spPrinter, weight1(8));
        rowP.addView(btnRefreshPrinters);
        card.addView(rowP);

        tvPrinterHint = Ui.text(this, "连接并配对电脑后，这里会列出电脑上已安装的打印机", 12, Ui.MUTED, false);
        tvPrinterHint.setPadding(0, Ui.dp(this, 6), 0, 0);
        card.addView(tvPrinterHint);

        LinearLayout rowC = hrow();
        TextView lblCopies = Ui.text(this, "打印份数", 13, Ui.TEXT, false);
        rowC.addView(lblCopies);
        spCopies = new Spinner(this);
        List<String> copyItems = new ArrayList<>();
        for (int i = 1; i <= 9; i++) {
            copyItems.add(i + " 份");
        }
        ArrayAdapter<String> copyAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, copyItems);
        copyAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spCopies.setAdapter(copyAdapter);
        LinearLayout.LayoutParams copiesLp = new LinearLayout.LayoutParams(Ui.dp(this, 120), ViewGroup.LayoutParams.WRAP_CONTENT);
        copiesLp.leftMargin = Ui.dp(this, 12);
        rowC.addView(spCopies, copiesLp);
        card.addView(rowC);
    }

    private void buildFilesCard(LinearLayout content) {
        LinearLayout card = addCard(content, "③ 选择文件并打印", "支持 PDF、JPG/JPEG/PNG/BMP/WEBP、DOC/DOCX、XLS/XLSX、TXT");

        btnPick = Ui.button(this, "选择文件（可多选）", false);
        btnPick.setOnClickListener(v -> pickFiles());
        btnClear = Ui.button(this, "清空", false);
        btnClear.setOnClickListener(v -> {
            if (printing) {
                toast("正在打印中，请等待完成或先取消上传");
                return;
            }
            files.clear();
            renderFiles();
        });
        LinearLayout row = hrow();
        row.addView(btnPick, weight1(8));
        row.addView(btnClear);
        card.addView(row);

        tvFileHint = Ui.text(this, FILE_HINT_EMPTY, 12, Ui.MUTED, false);
        tvFileHint.setPadding(0, Ui.dp(this, 8), 0, Ui.dp(this, 4));
        card.addView(tvFileHint);

        llFiles = new LinearLayout(this);
        llFiles.setOrientation(LinearLayout.VERTICAL);
        card.addView(llFiles);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgress(0);
        progressBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams pbLp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        pbLp.topMargin = Ui.dp(this, 10);
        card.addView(progressBar, pbLp);

        tvProgress = Ui.text(this, "", 13, Ui.MUTED, false);
        tvProgress.setPadding(0, Ui.dp(this, 6), 0, 0);
        card.addView(tvProgress);

        btnPrint = Ui.button(this, "开始打印", true);
        btnPrint.setTextSize(16);
        btnPrint.setOnClickListener(v -> startPrint());
        btnCancel = Ui.button(this, "取消上传", false);
        btnCancel.setVisibility(View.GONE);
        btnCancel.setOnClickListener(v -> {
            cancelFlag.set(true);
            btnCancel.setEnabled(false);
            tvProgress.setTextColor(Ui.WARN);
            tvProgress.setText("正在取消上传…");
            // 直接断开正在上传的连接：即使线程正阻塞在写数据上也能立刻取消
            ApiClient c = api;
            if (c != null) {
                c.abortUpload();
            }
        });
        LinearLayout rowBtn = hrow();
        LinearLayout.LayoutParams printLp = new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f);
        printLp.rightMargin = Ui.dp(this, 8);
        rowBtn.addView(btnPrint, printLp);
        rowBtn.addView(btnCancel);
        card.addView(rowBtn);
    }

    private void buildJobsCard(LinearLayout content) {
        LinearLayout card = addCard(content, "④ 最近打印记录", "来自电脑端 /api/jobs，最近的排在最前");

        btnRefreshJobs = Ui.button(this, "刷新记录", false);
        btnRefreshJobs.setOnClickListener(v -> refreshJobs());
        LinearLayout row = hrow();
        row.addView(btnRefreshJobs);
        card.addView(row);

        llJobs = new LinearLayout(this);
        llJobs.setOrientation(LinearLayout.VERTICAL);
        llJobs.setPadding(0, Ui.dp(this, 8), 0, 0);
        card.addView(llJobs);
    }

    // ===================================================================== 通用小工具
    private void post(Runnable r) {
        ui.post(r);
    }

    private void toast(String msg) {
        Toast.makeText(this, msg, Toast.LENGTH_LONG).show();
    }

    private static int parseIntSafe(String s, int fallback) {
        try {
            return Integer.parseInt(s.trim());
        } catch (Exception e) {
            return fallback;
        }
    }

    private static String formatSize(long bytes) {
        if (bytes < 0) {
            return "大小未知";
        }
        if (bytes < 1024) {
            return bytes + " B";
        }
        if (bytes < 1024L * 1024L) {
            return String.format(Locale.US, "%.1f KB", bytes / 1024.0);
        }
        return String.format(Locale.US, "%.1f MB", bytes / (1024.0 * 1024.0));
    }

    private static String extensionOf(String name) {
        if (name == null) {
            return "";
        }
        int idx = name.lastIndexOf('.');
        if (idx < 0 || idx == name.length() - 1) {
            return "";
        }
        return name.substring(idx).toLowerCase(Locale.ROOT);
    }

    private String describeIo(IOException e, String host, int port, boolean upload) {
        if (e instanceof SocketTimeoutException) {
            return upload
                    ? "上传超时：电脑端长时间没有响应，请检查 WiFi 后重试"
                    : "连接超时：请确认手机与电脑在同一 WiFi/局域网、电脑端 PrintBridge 已启动，且防火墙已放行";
        }
        if (e instanceof ConnectException) {
            return "连接失败：无法连接到电脑 " + host + ":" + port + "，请确认电脑端 PrintBridge 正在运行、IP 填写正确，且电脑防火墙已放行";
        }
        if (e instanceof UnknownHostException) {
            return "连接失败：无法解析地址 " + host + "，请检查填写的电脑 IP 是否正确";
        }
        if (e instanceof NoRouteToHostException) {
            return "连接失败：网络不可达，请检查手机是否已连接与电脑相同的 WiFi";
        }
        String m = e.getMessage();
        if (m == null || m.trim().isEmpty()) {
            m = e.getClass().getSimpleName();
        }
        return (upload ? "上传中断：" : "网络异常：") + m;
    }

    // ===================================================================== 自动发现
    private void startDiscovery() {
        if (discovering) {
            return;
        }
        discovering = true;
        btnDiscover.setEnabled(false);
        tvDiscoverHint.setTextColor(Ui.MUTED);
        tvDiscoverHint.setText("正在向局域网广播搜索电脑…（约 3 秒）");
        llDevices.removeAllViews();
        devices.clear();
        executor.execute(() -> {
            final List<Discovery.Device> found = Discovery.discover(2800, d -> post(() -> {
                devices.add(d);
                addDeviceRow(d);
            }));
            post(() -> {
                discovering = false;
                btnDiscover.setEnabled(true);
                if (found.isEmpty()) {
                    tvDiscoverHint.setTextColor(Ui.WARN);
                    tvDiscoverHint.setText("未发现电脑。请检查：① 手机与电脑连接同一 WiFi/局域网；② 电脑端 PrintBridge 已启动；③ 电脑防火墙已放行（TCP 8765 / UDP 45679）。也可以在下方手动填写电脑 IP:端口。");
                } else {
                    tvDiscoverHint.setTextColor(Ui.OK);
                    tvDiscoverHint.setText("发现 " + found.size() + " 台电脑，点击即可连接：");
                }
            });
        });
    }

    private void addDeviceRow(final Discovery.Device d) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(Ui.roundRect(Color.parseColor("#F3F8FF"), Ui.dp(this, 10), Ui.dp(this, 1), Ui.LINE));
        row.setPadding(Ui.dp(this, 12), Ui.dp(this, 10), Ui.dp(this, 12), Ui.dp(this, 10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = Ui.dp(this, 8);
        row.setLayoutParams(lp);

        String text = "💻 " + d.name + "\n" + d.host + ":" + d.port + (d.version.isEmpty() ? "" : "  ·  v" + d.version);
        TextView tv = Ui.text(this, text, 13, Ui.TEXT, false);
        tv.setLineSpacing(0f, 1.25f);
        row.addView(tv, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
        row.addView(Ui.text(this, "连接 ›", 14, Ui.PRIMARY, true));
        row.setOnClickListener(v -> {
            etAddress.setText(d.host + ":" + d.port);
            connectTo(d.host, d.port);
        });
        llDevices.addView(row);
    }

    // ===================================================================== 连接与配对
    private void onConnectClicked() {
        String raw = etAddress.getText().toString().trim();
        if (raw.isEmpty()) {
            toast("请输入电脑 IP:端口，例如 192.168.1.10:8765");
            return;
        }
        String s = raw.replace("http://", "").replace("https://", "");
        int slash = s.indexOf('/');
        if (slash >= 0) {
            s = s.substring(0, slash);
        }
        String host;
        int port = 8765;
        if (s.startsWith("[")) {
            int end = s.indexOf(']');
            if (end < 0) {
                toast("地址格式不正确，请输入 电脑IP:端口，例如 192.168.1.10:8765");
                return;
            }
            host = s.substring(1, end);
            if (s.length() > end + 2 && s.charAt(end + 1) == ':') {
                port = parseIntSafe(s.substring(end + 2), -1);
            }
        } else if (s.contains(":")) {
            int idx = s.lastIndexOf(':');
            host = s.substring(0, idx).trim();
            port = parseIntSafe(s.substring(idx + 1), -1);
        } else {
            host = s.trim();
        }
        if (host.isEmpty() || host.contains(" ") || port < 1 || port > 65535) {
            toast("地址格式不正确，请输入 电脑IP:端口，例如 192.168.1.10:8765");
            return;
        }
        connectTo(host, port);
    }

    private void connectTo(String host, int port) {
        targetHost = host;
        targetPort = port;
        api = null;
        paired = false;
        pairPanel.setVisibility(View.GONE);
        printers.clear();
        printerAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, new ArrayList<String>());
        printerAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spPrinter.setAdapter(printerAdapter);
        tvPrinterHint.setTextColor(Ui.MUTED);
        tvPrinterHint.setText("正在读取电脑上的打印机列表…");
        etAddress.setText(host + ":" + port);
        etAddress.setSelection(etAddress.getText().length());
        tvConnStatus.setTextColor(Ui.MUTED);
        tvConnStatus.setText("正在连接 " + host + ":" + port + " …");
        doConnect(host, port);
    }

    private void doConnect(final String host, final int port) {
        final ApiClient client = new ApiClient(host, port);
        final boolean sameAsSaved = host.equals(prefs.host()) && port == prefs.port();
        final String savedToken = sameAsSaved ? prefs.token() : "";
        final String savedCode = sameAsSaved ? prefs.pairCode() : "";
        executor.execute(() -> {
            try {
                ApiClient.PingInfo ping = client.ping();
                String extra = ping.name.isEmpty() ? "" : "（" + ping.name + "）";
                if (savedToken.isEmpty()) {
                    post(() -> onNeedPair(client, "已连接 " + host + ":" + port + extra,
                            "请输入电脑端显示的 6 位配对码完成首次配对"));
                    return;
                }
                try {
                    ApiClient.PrintersResult pr = client.getPrinters(savedToken);
                    prefs.saveSession(host, port, savedToken, savedCode);
                    post(() -> onConnected(client, pr, "已连接 " + host + ":" + port));
                } catch (ApiClient.ApiException e) {
                    if (!e.isAuth()) {
                        throw e;
                    }
                    // 401：自动用保存的配对码重新配对
                    if (savedCode.length() != 6) {
                        post(() -> onNeedPair(client, "配对已失效", "请输入电脑端显示的 6 位配对码重新配对"));
                        return;
                    }
                    String newToken;
                    try {
                        newToken = client.pair(savedCode, deviceName);
                    } catch (ApiClient.ApiException pe) {
                        post(() -> onNeedPair(client, "配对已失效",
                                "自动重配失败（" + pe.getMessage() + "），请输入电脑端最新的 6 位配对码"));
                        return;
                    }
                    prefs.saveSession(host, port, newToken, savedCode);
                    ApiClient.PrintersResult pr = client.getPrinters(newToken);
                    post(() -> onConnected(client, pr, "连接成功，已用保存的配对码自动恢复配对"));
                }
            } catch (ApiClient.ApiException e) {
                post(() -> onConnectFailed("连接失败：" + e.getMessage()));
            } catch (IOException e) {
                post(() -> onConnectFailed(describeIo(e, host, port, false)));
            }
        });
    }

    private void onNeedPair(ApiClient client, String title, String hint) {
        api = client;
        paired = false;
        tvConnStatus.setTextColor(Ui.WARN);
        tvConnStatus.setText(title);
        tvPairHint.setTextColor(Ui.WARN);
        tvPairHint.setText(hint);
        tvPrinterHint.setTextColor(Ui.MUTED);
        tvPrinterHint.setText("配对完成后自动读取电脑上的打印机列表");
        pairPanel.setVisibility(View.VISIBLE);
    }

    private void onConnectFailed(String message) {
        api = null;
        paired = false;
        pairPanel.setVisibility(View.GONE);
        tvConnStatus.setTextColor(Ui.BAD);
        tvConnStatus.setText(message);
        printers.clear();
        printerAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, new ArrayList<String>());
        printerAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spPrinter.setAdapter(printerAdapter);
        tvPrinterHint.setTextColor(Ui.MUTED);
        tvPrinterHint.setText("未连接电脑，无法读取打印机列表");
    }

    private void onConnected(final ApiClient client, final ApiClient.PrintersResult pr, String notice) {
        api = client;
        paired = true;
        tvConnStatus.setTextColor(Ui.OK);
        tvConnStatus.setText("已连接 " + client.address() + "（已配对，重启 App 免再配对）");
        pairPanel.setVisibility(View.GONE);
        etCode.setText("");
        applyPrinters(pr);
        tvProgress.setTextColor(Ui.OK);
        tvProgress.setText(notice == null ? "" : notice);
        refreshJobs();
    }

    private void doPair(String rawCode) {
        final String code = rawCode == null ? "" : rawCode.trim();
        if (!code.matches("\\d{6}")) {
            toast("请输入 6 位数字配对码（显示在电脑端 PrintBridge 窗口）");
            return;
        }
        if (targetHost == null || targetHost.isEmpty()) {
            toast("请先搜索或填写电脑 IP:端口");
            return;
        }
        final String host = targetHost;
        final int port = targetPort;
        final ApiClient client = (api != null && api.host().equals(host) && api.port() == port) ? api : new ApiClient(host, port);
        btnPair.setEnabled(false);
        tvPairHint.setTextColor(Ui.MUTED);
        tvPairHint.setText("正在配对…");
        executor.execute(() -> {
            try {
                String token = client.pair(code, deviceName);
                prefs.saveSession(host, port, token, code);
                ApiClient.PrintersResult pr = client.getPrinters(token);
                post(() -> {
                    btnPair.setEnabled(true);
                    etCode.setText("");
                    onConnected(client, pr, "配对成功，可以开始打印了");
                });
            } catch (ApiClient.ApiException e) {
                post(() -> {
                    btnPair.setEnabled(true);
                    tvPairHint.setTextColor(Ui.BAD);
                    if (e.status == 403) {
                        tvPairHint.setText("配对码错误，请查看电脑端 PrintBridge 窗口显示的 6 位配对码");
                    } else {
                        tvPairHint.setText("配对失败：" + e.getMessage());
                    }
                });
            } catch (IOException e) {
                post(() -> {
                    btnPair.setEnabled(true);
                    tvPairHint.setTextColor(Ui.BAD);
                    tvPairHint.setText(describeIo(e, host, port, false));
                });
            }
        });
    }

    // ===================================================================== 打印机
    private int defaultIndex() {
        for (int i = 0; i < printers.size(); i++) {
            if (defaultPrinter != null && !defaultPrinter.isEmpty() && printers.get(i).name.equals(defaultPrinter)) {
                return i;
            }
            if (printers.get(i).isDefault) {
                return i;
            }
        }
        return -1;
    }

    private void applyPrinters(ApiClient.PrintersResult pr) {
        defaultPrinter = pr.defaultPrinter == null ? "" : pr.defaultPrinter;
        printers.clear();
        printers.addAll(pr.printers);
        List<String> names = new ArrayList<>();
        for (ApiClient.Printer p : printers) {
            StringBuilder sb = new StringBuilder(p.name);
            if (p.isDefault) {
                sb.append("（默认）");
            }
            if (p.status != null && !p.status.isEmpty()) {
                sb.append(" · ").append(p.status);
            }
            names.add(sb.toString());
        }
        int sel = 0;
        if (names.isEmpty()) {
            names.add("未检测到打印机");
            tvPrinterHint.setTextColor(Ui.BAD);
            tvPrinterHint.setText("电脑端未检测到已安装的打印机，请先在 Windows 电脑上安装打印机驱动并确认可以正常打印。");
        } else {
            int def = defaultIndex();
            if (def >= 0) {
                sel = def;
            } else {
                String saved = prefs.printer();
                for (int i = 0; i < printers.size(); i++) {
                    if (printers.get(i).name.equals(saved)) {
                        sel = i;
                        break;
                    }
                }
            }
            if (defaultPrinter.isEmpty()) {
                tvPrinterHint.setTextColor(Ui.WARN);
                tvPrinterHint.setText("⚠ 电脑端未设置默认打印机，请在上方手动选择一台打印机后再打印。");
            } else {
                tvPrinterHint.setTextColor(Ui.MUTED);
                tvPrinterHint.setText("系统默认打印机：" + defaultPrinter + "（共 " + printers.size() + " 台，可在上方切换）");
            }
        }
        printerAdapter = new ArrayAdapter<>(this, android.R.layout.simple_spinner_item, names);
        printerAdapter.setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item);
        spPrinter.setAdapter(printerAdapter);
        spPrinter.setSelection(Math.min(sel, names.size() - 1));
    }

    private void refreshPrinters(final boolean manual) {
        final ApiClient client = api;
        if (client == null || !paired) {
            if (manual) {
                toast("请先连接并配对电脑");
            }
            return;
        }
        if (manual) {
            btnRefreshPrinters.setEnabled(false);
        }
        executor.execute(() -> {
            try {
                ApiClient.PrintersResult pr = callAuthed(client, token -> client.getPrinters(token));
                post(() -> {
                    btnRefreshPrinters.setEnabled(true);
                    applyPrinters(pr);
                    if (manual) {
                        tvProgress.setTextColor(Ui.OK);
                        tvProgress.setText("已刷新打印机列表（共 " + pr.printers.size() + " 台）");
                    }
                });
            } catch (ApiClient.ApiException e) {
                post(() -> {
                    btnRefreshPrinters.setEnabled(true);
                    if (e.isAuth()) {
                        handleAuthError(e);
                    } else if (manual) {
                        tvProgress.setTextColor(Ui.BAD);
                        tvProgress.setText("刷新打印机失败：" + e.getMessage());
                    }
                });
            } catch (IOException e) {
                post(() -> {
                    btnRefreshPrinters.setEnabled(true);
                    if (manual) {
                        toast(describeIo(e, client.host(), client.port(), false));
                    }
                });
            }
        });
    }

    // ===================================================================== 鉴权重试（401 自动用保存的配对码重配）
    private <T> T callAuthed(ApiClient client, AuthedCall<T> call) throws IOException, ApiClient.ApiException {
        String token = prefs.token();
        try {
            return call.run(token);
        } catch (ApiClient.ApiException e) {
            if (!e.isAuth()) {
                throw e;
            }
            String code = prefs.pairCode();
            if (code == null || code.length() != 6) {
                throw new ApiClient.ApiException(401, "配对已失效，请输入电脑端显示的 6 位配对码");
            }
            String newToken;
            try {
                newToken = client.pair(code, deviceName);
            } catch (ApiClient.ApiException pe) {
                throw new ApiClient.ApiException(401, "配对已失效，自动重新配对失败（" + pe.getMessage() + "），请输入电脑端最新的 6 位配对码");
            }
            prefs.saveSession(client.host(), client.port(), newToken, code);
            return call.run(newToken);
        }
    }

    private void handleAuthError(ApiClient.ApiException e) {
        paired = false;
        pairPanel.setVisibility(View.VISIBLE);
        tvPairHint.setTextColor(Ui.BAD);
        tvPairHint.setText(e.getMessage());
        tvConnStatus.setTextColor(Ui.WARN);
        tvConnStatus.setText("配对已失效，请重新输入电脑端显示的 6 位配对码");
    }

    // ===================================================================== 二维码
    private void scanQr() {
        Intent take = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
        try {
            if (take.resolveActivity(getPackageManager()) == null) {
                toast("未找到相机应用，请手动输入电脑 IP:端口 和 6 位配对码");
                return;
            }
            startActivityForResult(take, REQ_QR);
        } catch (ActivityNotFoundException e) {
            toast("未找到相机应用，请手动输入电脑 IP:端口 和 6 位配对码");
        }
    }

    @SuppressWarnings("deprecation")
    private void handleQrResult(String text) {
        if (text == null || text.trim().isEmpty()) {
            toast("未能识别二维码：请把电脑端窗口里的二维码拍大拍清晰，或手动输入地址和配对码");
            return;
        }
        try {
            Uri u = Uri.parse(text.trim());
            if (!"printbridge".equalsIgnoreCase(u.getScheme())) {
                throw new IllegalArgumentException("bad scheme");
            }
            String host = u.getQueryParameter("host");
            String portStr = u.getQueryParameter("port");
            String code = u.getQueryParameter("code");
            if (host == null || host.trim().isEmpty()) {
                throw new IllegalArgumentException("no host");
            }
            int port = 8765;
            if (portStr != null && !portStr.trim().isEmpty()) {
                port = Integer.parseInt(portStr.trim());
            }
            if (port < 1 || port > 65535) {
                throw new IllegalArgumentException("bad port");
            }
            connectTo(host.trim(), port);
            if (code != null && code.matches("\\d{6}")) {
                etCode.setText(code);
                doPair(code);
            } else {
                toast("二维码中不含配对码，请手动输入电脑端显示的 6 位配对码");
            }
        } catch (Exception e) {
            toast("二维码内容不是 PrintBridge 配对信息，请扫描电脑端窗口右下角的二维码");
        }
    }

    // ===================================================================== 选择文件
    private void pickFiles() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
        intent.addCategory(Intent.CATEGORY_OPENABLE);
        intent.setType("*/*");
        intent.putExtra(Intent.EXTRA_MIME_TYPES, MIME_TYPES);
        intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
        try {
            startActivityForResult(intent, REQ_PICK);
        } catch (ActivityNotFoundException e) {
            toast("未找到系统文件选择器，无法选择文件");
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_PICK) {
            if (resultCode != RESULT_OK || data == null) {
                return;
            }
            List<Uri> uris = new ArrayList<>();
            ClipData clip = data.getClipData();
            if (clip != null) {
                for (int i = 0; i < clip.getItemCount(); i++) {
                    Uri u = clip.getItemAt(i).getUri();
                    if (u != null) {
                        uris.add(u);
                    }
                }
            } else if (data.getData() != null) {
                uris.add(data.getData());
            }
            if (printing) {
                toast("正在打印中，请等待完成后再添加文件");
                return;
            }
            for (Uri u : uris) {
                addFile(u);
            }
        } else if (requestCode == REQ_QR) {
            if (resultCode != RESULT_OK || data == null) {
                return;
            }
            Object extra = data.getParcelableExtra("data");
            if (extra instanceof Bitmap) {
                handleQrResult(QrDecoder.decode((Bitmap) extra));
            } else {
                toast("未获取到二维码照片，请重试或手动输入地址和配对码");
            }
        }
    }

    @SuppressWarnings("deprecation")
    private void addFile(Uri uri) {
        String name = null;
        long size = -1;
        Cursor cur = null;
        try {
            cur = getContentResolver().query(uri, new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE}, null, null, null);
            if (cur != null && cur.moveToFirst()) {
                int ni = cur.getColumnIndex(OpenableColumns.DISPLAY_NAME);
                int si = cur.getColumnIndex(OpenableColumns.SIZE);
                if (ni >= 0 && !cur.isNull(ni)) {
                    name = cur.getString(ni);
                }
                if (si >= 0 && !cur.isNull(si)) {
                    size = cur.getLong(si);
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (cur != null) {
                cur.close();
            }
        }
        if (name == null || name.trim().isEmpty()) {
            String last = uri.getLastPathSegment();
            name = last == null ? "未命名文件" : last.substring(last.lastIndexOf('/') + 1);
        }
        FileItem f = new FileItem();
        f.uri = uri;
        f.name = name;
        f.size = size;
        files.add(f);
        renderFiles();
    }

    private void updateFileStatus(FileItem f, int state, String text, int color) {
        f.state = state;
        f.statusText = text;
        f.statusColor = color;
        if (f.statusView != null) {
            f.statusView.setText(text);
            f.statusView.setTextColor(color);
        }
    }

    private void renderFiles() {
        llFiles.removeAllViews();
        if (!printing && tvProgress != null && tvProgress.getText().toString().startsWith("本次共")) {
            // 文件列表变了，上一次的「本次共 N 个文件…」汇总已不再对应当前列表，清掉避免误导
            tvProgress.setText("");
        }
        if (files.isEmpty()) {
            tvFileHint.setText(FILE_HINT_EMPTY);
            return;
        }
        tvFileHint.setText("已选择 " + files.size() + " 个文件，点击下方“开始打印”将按顺序逐个上传：");
        for (int i = 0; i < files.size(); i++) {
            final FileItem f = files.get(i);
            LinearLayout box = new LinearLayout(this);
            box.setOrientation(LinearLayout.VERTICAL);
            box.setBackground(Ui.roundRect(Ui.SOFT, Ui.dp(this, 10), Ui.dp(this, 1), Ui.LINE));
            box.setPadding(Ui.dp(this, 12), Ui.dp(this, 9), Ui.dp(this, 12), Ui.dp(this, 9));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(this, 7);
            box.setLayoutParams(lp);

            LinearLayout top = new LinearLayout(this);
            top.setOrientation(LinearLayout.HORIZONTAL);
            top.setGravity(Gravity.CENTER_VERTICAL);
            TextView tvName = Ui.text(this, (i + 1) + ". " + f.name, 14, Ui.TEXT, true);
            top.addView(tvName, new LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f));
            top.addView(Ui.text(this, formatSize(f.size), 12, Ui.MUTED, false));
            TextView tvDel = Ui.text(this, "移除", 12, Ui.PRIMARY, false);
            tvDel.setPadding(Ui.dp(this, 10), Ui.dp(this, 4), 0, Ui.dp(this, 4));
            top.addView(tvDel);
            box.addView(top);

            f.statusView = Ui.text(this, f.statusText, 12, f.statusColor, false);
            f.statusView.setPadding(0, Ui.dp(this, 4), 0, 0);
            box.addView(f.statusView);

            tvDel.setOnClickListener(v -> {
                if (printing) {
                    toast("正在打印中，请等待完成或取消后再移除文件");
                    return;
                }
                files.remove(f);
                renderFiles();
            });
            llFiles.addView(box);
        }
    }

    private InputStream openUri(Uri uri) throws IOException {
        InputStream in = getContentResolver().openInputStream(uri);
        if (in == null) {
            throw new IOException("无法打开所选文件（可能已被移动或删除）");
        }
        return in;
    }

    private long copyUriToFile(Uri uri, File dest) throws IOException {
        InputStream in = openUri(uri);
        FileOutputStream out = new FileOutputStream(dest);
        try {
            byte[] buf = new byte[64 * 1024];
            int n;
            long total = 0;
            while ((n = in.read(buf)) != -1) {
                out.write(buf, 0, n);
                total += n;
                if (total > ApiClient.MAX_UPLOAD_BYTES + 1) {
                    break;
                }
            }
            out.flush();
            return total;
        } finally {
            try {
                in.close();
            } catch (IOException ignored) {
            }
            try {
                out.close();
            } catch (IOException ignored) {
            }
        }
    }

    // ===================================================================== 开始打印
    private void startPrint() {
        if (printing) {
            return;
        }
        if (api == null || !paired) {
            toast("请先连接电脑并完成配对（输入电脑端显示的 6 位配对码）");
            return;
        }
        if (files.isEmpty()) {
            toast("请先点击“选择文件”添加要打印的文件");
            return;
        }
        if (printers.isEmpty()) {
            toast("电脑端未检测到打印机，请先在 Windows 电脑上安装打印机驱动");
            return;
        }
        int pos = spPrinter.getSelectedItemPosition();
        if (pos < 0 || pos >= printers.size()) {
            toast("请先在打印设置中选择一台打印机");
            return;
        }
        final String printerName = printers.get(pos).name;
        final int copies = spCopies.getSelectedItemPosition() + 1;
        final ApiClient client = api;
        final int count = files.size();
        printing = true;
        cancelFlag.set(false);
        btnPrint.setEnabled(false);
        btnPick.setEnabled(false);
        btnClear.setEnabled(false);
        btnDiscover.setEnabled(false);
        btnConnect.setEnabled(false);
        btnRefreshPrinters.setEnabled(false);
        btnCancel.setEnabled(true);
        btnCancel.setVisibility(View.VISIBLE);
        progressBar.setVisibility(View.VISIBLE);
        progressBar.setProgress(0);
        for (FileItem f : files) {
            updateFileStatus(f, STATE_PENDING, "等待上传", Ui.MUTED);
        }
        tvProgress.setTextColor(Ui.MUTED);
        tvProgress.setText("准备上传 " + count + " 个文件到 " + printerName + " …");

        executor.execute(() -> {
            int okCount = 0;
            int failCount = 0;
            int cancelCount = 0;
            boolean authExpired = false;

            for (int i = 0; i < count; i++) {
                final FileItem f = files.get(i);
                final int fileNo = i + 1;
                if (cancelFlag.get()) {
                    cancelCount++;
                    post(() -> updateFileStatus(f, STATE_CANCELED, "已取消（未上传）", Ui.WARN));
                    continue;
                }
                // 本地预检查：扩展名与大小（与电脑端规则一致，省去无效上传）
                final String ext = extensionOf(f.name);
                if (!SUPPORTED_EXTS.contains(ext)) {
                    failCount++;
                    final String msg = "✘ 不支持的文件类型：" + (ext.isEmpty() ? "（无扩展名）" : ext)
                            + "。支持 PDF、JPG/JPEG/PNG/BMP/WEBP、DOC/DOCX、XLS/XLSX、TXT";
                    post(() -> updateFileStatus(f, STATE_FAILED, msg, Ui.BAD));
                    continue;
                }
                if (f.size > ApiClient.MAX_UPLOAD_BYTES) {
                    failCount++;
                    final String msg = "✘ 文件过大：" + formatSize(f.size) + "，超过 100MB 限制";
                    post(() -> updateFileStatus(f, STATE_FAILED, msg, Ui.BAD));
                    continue;
                }

                // 上传前先向电脑端确认目标打印机仍然存在（?fresh=1 跳过电脑端几秒钟的列表缓存），
                // 顺带校验配对令牌是否仍有效（失效会自动重配）。避免白白上传几十 MB 后电脑端才返回 404。
                final ApiClient.PrintersResult snapshot;
                try {
                    snapshot = callAuthed(client, token -> client.getPrinters(token, true));
                } catch (ApiClient.ApiException e) {
                    failCount++;
                    final String emsg = e.getMessage();
                    if (e.isAuth()) {
                        authExpired = true;
                    }
                    post(() -> updateFileStatus(f, STATE_FAILED, "✘ " + emsg, Ui.BAD));
                    continue;
                } catch (IOException e) {
                    failCount++;
                    final String emsg = describeIo(e, client.host(), client.port(), false);
                    post(() -> updateFileStatus(f, STATE_FAILED, "✘ " + emsg, Ui.BAD));
                    continue;
                }
                boolean printerExists = false;
                for (ApiClient.Printer p : snapshot.printers) {
                    if (printerName.equals(p.name)) {
                        printerExists = true;
                        break;
                    }
                }
                if (!printerExists) {
                    failCount++;
                    final String msg = "✘ 打印机不存在：" + printerName
                            + "（电脑端当前打印机列表里没有这台打印机），请点击「刷新」后重新选择";
                    post(() -> updateFileStatus(f, STATE_FAILED, msg, Ui.BAD));
                    continue;
                }

                File tempFile = null;
                try {
                    final ApiClient.StreamOpener opener;
                    final long total;
                    if (f.size > 0) {
                        opener = () -> openUri(f.uri);
                        total = f.size;
                    } else {
                        tempFile = File.createTempFile("pb_upload_", ".tmp", getCacheDir());
                        long copied = copyUriToFile(f.uri, tempFile);
                        if (copied > ApiClient.MAX_UPLOAD_BYTES) {
                            failCount++;
                            final String msg = "✘ 文件过大：超过 100MB 限制";
                            post(() -> updateFileStatus(f, STATE_FAILED, msg, Ui.BAD));
                            continue;
                        }
                        total = copied;
                        final File tf = tempFile;
                        opener = () -> new FileInputStream(tf);
                    }
                    final long grandTotal = total;
                    final File cleanup = tempFile;

                    post(() -> {
                        updateFileStatus(f, STATE_UPLOADING, "上传中 0%", Ui.PRIMARY);
                        progressBar.setProgress(0);
                        tvProgress.setTextColor(Ui.MUTED);
                        tvProgress.setText("正在上传 (" + fileNo + "/" + count + ")：" + f.name);
                    });
                    final long[] lastUi = {0};
                    try {
                        ApiClient.PrintResult result = callAuthed(client, token -> client.printFile(
                                token, f.name, printerName, copies, opener, grandTotal,
                                (sent, totalBytes) -> {
                                    long now = System.currentTimeMillis();
                                    int pct = totalBytes > 0 ? (int) Math.min(100, sent * 100 / totalBytes) : 0;
                                    if (now - lastUi[0] >= 100 || sent >= totalBytes) {
                                        lastUi[0] = now;
                                        final int fpct = pct;
                                        final long fsent = sent;
                                        final long ftotal = totalBytes;
                                        post(() -> {
                                            if (!printing) {
                                                return;
                                            }
                                            progressBar.setProgress(fpct);
                                            tvProgress.setText("正在上传 (" + fileNo + "/" + count + ")：" + f.name
                                                    + "  " + fpct + "%（" + formatSize(fsent) + " / " + formatSize(ftotal) + "）");
                                            updateFileStatus(f, STATE_UPLOADING, "上传中 " + fpct + "%", Ui.PRIMARY);
                                        });
                                    }
                                },
                                cancelFlag));
                        okCount++;
                        final String msg = "✔ " + (result.message == null || result.message.isEmpty() ? "已提交打印队列" : result.message);
                        post(() -> {
                            updateFileStatus(f, STATE_SUCCESS, msg, Ui.OK);
                            progressBar.setProgress(100);
                        });
                    } catch (ApiClient.CancelledException ce) {
                        cancelCount++;
                        post(() -> updateFileStatus(f, STATE_CANCELED, "已取消上传", Ui.WARN));
                    } catch (ApiClient.ApiException e) {
                        failCount++;
                        final String emsg = e.getMessage();
                        if (e.isAuth()) {
                            authExpired = true;
                            post(() -> updateFileStatus(f, STATE_FAILED, "✘ " + emsg, Ui.BAD));
                        } else {
                            String prefix = e.status == 413 || e.status == 415 || e.status == 404 ? "✘ " : "✘ 打印失败：";
                            post(() -> updateFileStatus(f, STATE_FAILED, prefix + emsg, Ui.BAD));
                        }
                    } catch (IOException e) {
                        failCount++;
                        final String emsg = describeIo(e, client.host(), client.port(), true);
                        post(() -> updateFileStatus(f, STATE_FAILED, "✘ " + emsg, Ui.BAD));
                    } finally {
                        if (cleanup != null) {
                            //noinspection ResultOfMethodCallIgnored
                            cleanup.delete();
                        }
                    }
                } catch (IOException e) {
                    failCount++;
                    String m = e.getMessage();
                    final String emsg = "✘ 读取文件失败：" + (m == null || m.trim().isEmpty() ? e.getClass().getSimpleName() : m);
                    post(() -> updateFileStatus(f, STATE_FAILED, emsg, Ui.BAD));
                    if (tempFile != null) {
                        //noinspection ResultOfMethodCallIgnored
                        tempFile.delete();
                    }
                }
            }
            final int okF = okCount;
            final int failF = failCount;
            final int cancelF = cancelCount;
            final boolean authF = authExpired;
            post(() -> finishPrint(okF, failF, cancelF, authF));
        });
    }

    private void finishPrint(int okCount, int failCount, int cancelCount, boolean authExpired) {
        printing = false;
        btnPrint.setEnabled(true);
        btnPick.setEnabled(true);
        btnClear.setEnabled(true);
        btnDiscover.setEnabled(true);
        btnConnect.setEnabled(true);
        btnRefreshPrinters.setEnabled(true);
        btnCancel.setVisibility(View.GONE);
        btnCancel.setEnabled(true);
        progressBar.setVisibility(View.GONE);

        StringBuilder sb = new StringBuilder();
        sb.append("本次共 ").append(okCount + failCount + cancelCount).append(" 个文件：成功 ").append(okCount).append(" 个，失败 ").append(failCount).append(" 个");
        if (cancelCount > 0) {
            sb.append("，取消 ").append(cancelCount).append(" 个");
        }
        tvProgress.setTextColor(failCount > 0 ? (okCount > 0 ? Ui.WARN : Ui.BAD) : Ui.OK);
        tvProgress.setText(sb.toString());

        if (authExpired) {
            paired = false;
            pairPanel.setVisibility(View.VISIBLE);
            tvPairHint.setTextColor(Ui.BAD);
            tvPairHint.setText("配对已失效且自动重配失败：请输入电脑端窗口显示的最新 6 位配对码，配对成功后重新点击“开始打印”。");
            tvConnStatus.setTextColor(Ui.WARN);
            tvConnStatus.setText("配对已失效，请重新输入电脑端显示的 6 位配对码");
        }
        refreshJobs();
    }

    // ===================================================================== 最近打印记录
    private void renderJobsHint(String text) {
        llJobs.removeAllViews();
        llJobs.addView(Ui.text(this, text, 12, Ui.MUTED, false));
    }

    private void refreshJobs() {
        final ApiClient client = api;
        if (client == null || !paired) {
            renderJobsHint("连接电脑并配对后，这里显示电脑端最近 20 条打印记录");
            return;
        }
        executor.execute(() -> {
            try {
                final List<ApiClient.Job> jobs = callAuthed(client, token -> client.getJobs(token));
                post(() -> renderJobs(jobs));
            } catch (ApiClient.ApiException e) {
                if (e.isAuth()) {
                    post(() -> handleAuthError(e));
                }
            } catch (IOException e) {
                post(() -> renderJobsHint("读取打印记录失败：" + describeIo(e, client.host(), client.port(), false)));
            }
        });
    }

    private void renderJobs(List<ApiClient.Job> jobs) {
        llJobs.removeAllViews();
        if (jobs == null || jobs.isEmpty()) {
            llJobs.addView(Ui.text(this, "暂无打印记录。打印成功后会自动刷新。", 12, Ui.MUTED, false));
            return;
        }
        for (int i = 0; i < jobs.size(); i++) {
            ApiClient.Job j = jobs.get(i);
            LinearLayout box = new LinearLayout(this);
            box.setOrientation(LinearLayout.VERTICAL);
            box.setBackground(Ui.roundRect(Ui.SOFT, Ui.dp(this, 10), Ui.dp(this, 1), Ui.LINE));
            box.setPadding(Ui.dp(this, 12), Ui.dp(this, 8), Ui.dp(this, 12), Ui.dp(this, 8));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
            lp.bottomMargin = Ui.dp(this, 6);
            box.setLayoutParams(lp);

            TextView line1 = Ui.text(this, (j.ok ? "✔ " : "✘ ") + j.filename, 13, j.ok ? Ui.OK : Ui.BAD, true);
            box.addView(line1);
            TextView line2 = Ui.text(this, "打印机：" + j.printer + "　份数：" + j.copies + "　时间：" + j.time, 12, Ui.MUTED, false);
            line2.setPadding(0, Ui.dp(this, 2), 0, 0);
            box.addView(line2);
            TextView line3 = Ui.text(this, "结果：" + j.result, 12, j.ok ? Ui.TEXT : Ui.BAD, false);
            line3.setPadding(0, Ui.dp(this, 2), 0, 0);
            box.addView(line3);
            llJobs.addView(box);
        }
    }
}
