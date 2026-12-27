package com.printbridge.app;

import android.content.Context;
import android.content.SharedPreferences;

/** 本机保存的连接信息：电脑地址、token、配对码（仅存本机 SharedPreferences）。 */
public final class Prefs {
    private static final String FILE = "printbridge";
    private static final String K_HOST = "host";
    private static final String K_PORT = "port";
    private static final String K_TOKEN = "token";
    private static final String K_CODE = "pair_code";
    private static final String K_PRINTER = "printer";

    private final SharedPreferences sp;

    public Prefs(Context ctx) {
        this.sp = ctx.getApplicationContext().getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public String host() { return sp.getString(K_HOST, ""); }

    public int port() { return sp.getInt(K_PORT, 8765); }

    public String token() { return sp.getString(K_TOKEN, ""); }

    public String pairCode() { return sp.getString(K_CODE, ""); }

    public String printer() { return sp.getString(K_PRINTER, ""); }

    public boolean hasSession() {
        return !host().isEmpty() && port() > 0;
    }

    /** 保存完整会话（配对成功后调用）。 */
    public void saveSession(String host, int port, String token, String pairCode) {
        SharedPreferences.Editor ed = sp.edit();
        ed.putString(K_HOST, host == null ? "" : host);
        ed.putInt(K_PORT, port);
        ed.putString(K_TOKEN, token == null ? "" : token);
        ed.putString(K_CODE, pairCode == null ? "" : pairCode);
        ed.apply();
    }

    /** 仅记住目标地址（换电脑或需要重新配对时）。 */
    public void saveTarget(String host, int port) {
        sp.edit().putString(K_HOST, host == null ? "" : host).putInt(K_PORT, port).apply();
    }

    public void clearToken() {
        sp.edit().putString(K_TOKEN, "").apply();
    }

    public void savePrinter(String printer) {
        sp.edit().putString(K_PRINTER, printer == null ? "" : printer).apply();
    }
}
