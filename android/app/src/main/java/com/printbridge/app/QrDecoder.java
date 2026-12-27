package com.printbridge.app;

import android.graphics.Bitmap;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.MultiFormatReader;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.common.HybridBinarizer;

import java.util.Collections;
import java.util.EnumMap;
import java.util.Map;

/** 用 ZXing 本地核心解码二维码图片（不联网、无第三方在线服务）。 */
public final class QrDecoder {
    private QrDecoder() {
    }

    public static String decode(Bitmap bmp) {
        if (bmp == null) {
            return null;
        }
        try {
            int w = bmp.getWidth();
            int h = bmp.getHeight();
            if (w < 16 || h < 16) {
                return null;
            }
            int[] pixels = new int[w * h];
            bmp.getPixels(pixels, 0, w, 0, 0, w, h);
            RGBLuminanceSource source = new RGBLuminanceSource(w, h, pixels);
            BinaryBitmap bitmap = new BinaryBitmap(new HybridBinarizer(source));
            Map<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
            hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
            hints.put(DecodeHintType.POSSIBLE_FORMATS, Collections.singletonList(BarcodeFormat.QR_CODE));
            Result result = new MultiFormatReader().decode(bitmap, hints);
            return result == null ? null : result.getText();
        } catch (Throwable t) {
            return null;
        }
    }
}
