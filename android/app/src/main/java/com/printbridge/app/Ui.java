package com.printbridge.app;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.util.TypedValue;
import android.widget.Button;
import android.widget.TextView;

/** 界面样式小工具：统一配色、圆角卡片和按钮，减少重复代码。 */
public final class Ui {
    public static final int BG = Color.parseColor("#F3F6FB");
    public static final int CARD = Color.parseColor("#FFFFFF");
    public static final int SOFT = Color.parseColor("#FAFCFF");
    public static final int PRIMARY = Color.parseColor("#1F6FEB");
    public static final int PRIMARY_DARK = Color.parseColor("#1558C0");
    public static final int PRIMARY_SOFT = Color.parseColor("#EEF3FB");
    public static final int TEXT = Color.parseColor("#1F2937");
    public static final int MUTED = Color.parseColor("#6B7280");
    public static final int OK = Color.parseColor("#15803D");
    public static final int BAD = Color.parseColor("#B91C1C");
    public static final int WARN = Color.parseColor("#B45309");
    public static final int LINE = Color.parseColor("#DBE4F0");

    private Ui() {
    }

    public static int dp(Context c, float v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, c.getResources().getDisplayMetrics()));
    }

    public static GradientDrawable roundRect(int fill, float radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(radiusPx);
        return d;
    }

    public static GradientDrawable roundRect(int fill, float radiusPx, float strokePx, int strokeColor) {
        GradientDrawable d = roundRect(fill, radiusPx);
        d.setStroke(Math.max(1, Math.round(strokePx)), strokeColor);
        return d;
    }

    public static TextView text(Context c, String s, float sp, int color, boolean bold) {
        TextView tv = new TextView(c);
        tv.setText(s);
        tv.setTextSize(sp);
        tv.setTextColor(color);
        tv.setTypeface(bold ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
        tv.setLineSpacing(0f, 1.18f);
        return tv;
    }

    public static Button button(Context c, String s, boolean primary) {
        Button b = new Button(c);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(14);
        b.setTextColor(primary ? Color.WHITE : PRIMARY_DARK);
        b.setTypeface(primary ? Typeface.DEFAULT_BOLD : Typeface.DEFAULT);
        b.setBackground(roundRect(primary ? PRIMARY : PRIMARY_SOFT, dp(c, 10)));
        b.setPadding(dp(c, 14), dp(c, 9), dp(c, 14), dp(c, 9));
        b.setMinHeight(0);
        b.setMinWidth(0);
        b.setMinimumHeight(0);
        b.setMinimumWidth(0);
        b.setElevation(0f);
        b.setStateListAnimator(null);
        return b;
    }
}
