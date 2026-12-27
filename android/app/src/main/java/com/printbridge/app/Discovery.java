package com.printbridge.app;

import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** 局域网 UDP 自动发现：向 45679 广播，收集电脑端 PrintBridge 的应答。 */
public final class Discovery {
    public static final int UDP_PORT = 45679;
    public static final String MAGIC = "PRINTBRIDGE_DISCOVER_V1";

    public static final class Device {
        public final String name;
        public final String host;
        public final int port;
        public final String version;

        public Device(String name, String host, int port, String version) {
            this.name = name;
            this.host = host;
            this.port = port;
            this.version = version;
        }

        public String key() {
            return host + ":" + port;
        }
    }

    public interface Listener {
        void onFound(Device device);
    }

    private Discovery() {
    }

    /** 阻塞执行（约 timeoutMs 毫秒），必须在后台线程调用。发现一台就回调一次。 */
    public static List<Device> discover(int timeoutMs, Listener listener) {
        final Map<String, Device> found = new LinkedHashMap<>();
        DatagramSocket sock = null;
        try {
            sock = new DatagramSocket();
            sock.setBroadcast(true);
            byte[] req = MAGIC.getBytes(StandardCharsets.US_ASCII);

            List<InetAddress> targets = new ArrayList<>();
            try {
                targets.add(InetAddress.getByName("255.255.255.255"));
            } catch (Exception ignored) {
            }
            try {
                Enumeration<NetworkInterface> nis = NetworkInterface.getNetworkInterfaces();
                for (NetworkInterface ni : Collections.list(nis)) {
                    if (!ni.isUp() || ni.isLoopback()) {
                        continue;
                    }
                    for (InterfaceAddress ia : ni.getInterfaceAddresses()) {
                        InetAddress b = ia.getBroadcast();
                        if (b != null && !targets.contains(b)) {
                            targets.add(b);
                        }
                    }
                }
            } catch (Exception ignored) {
            }

            long start = System.currentTimeMillis();
            long deadline = start + timeoutMs;
            long lastSend = 0;
            byte[] buf = new byte[2048];
            while (System.currentTimeMillis() < deadline) {
                long now = System.currentTimeMillis();
                if (now - lastSend >= 650) {
                    lastSend = now;
                    for (InetAddress t : targets) {
                        try {
                            sock.send(new DatagramPacket(req, req.length, t, UDP_PORT));
                        } catch (Exception ignored) {
                        }
                    }
                }
                long remain = deadline - System.currentTimeMillis();
                if (remain <= 0) {
                    break;
                }
                sock.setSoTimeout((int) Math.min(250, remain));
                DatagramPacket resp = new DatagramPacket(buf, buf.length);
                try {
                    sock.receive(resp);
                } catch (SocketTimeoutException te) {
                    continue;
                } catch (Exception e) {
                    break;
                }
                try {
                    String text = new String(resp.getData(), resp.getOffset(), resp.getLength(), StandardCharsets.UTF_8);
                    JSONObject o = new JSONObject(text);
                    if (!"PrintBridge".equals(o.optString("service"))) {
                        continue;
                    }
                    String host = resp.getAddress().getHostAddress();
                    int port = o.optInt("http_port", 8765);
                    String name = o.optString("name", "电脑");
                    String ver = o.optString("version", "");
                    Device d = new Device(name, host, port, ver);
                    if (!found.containsKey(d.key())) {
                        found.put(d.key(), d);
                        if (listener != null) {
                            listener.onFound(d);
                        }
                    }
                } catch (Exception ignored) {
                }
            }
        } catch (Exception ignored) {
        } finally {
            if (sock != null) {
                try {
                    sock.close();
                } catch (Exception ignored) {
                }
            }
        }
        return new ArrayList<>(found.values());
    }
}
