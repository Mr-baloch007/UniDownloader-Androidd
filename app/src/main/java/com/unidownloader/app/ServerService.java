package com.unidownloader.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import com.chaquo.python.PyObject;

import java.io.File;

public class ServerService extends Service {
    private static final String CHANNEL_ID = "unidownloader_server";

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
        Notification notification = new Notification.Builder(this, CHANNEL_ID)
                .setContentTitle("UniDownloader is ready")
                .setContentText("Local download engine is running")
                .setSmallIcon(android.R.drawable.stat_sys_download)
                .setOngoing(true)
                .build();
        startForeground(1001, notification);

        try {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }
            Python py = Python.getInstance();

            File appData = new File(getFilesDir(), "UniDownloader");
            if (!appData.exists()) appData.mkdirs();

            PyObject os = py.getModule("os");
            os.get("environ").callAttr("__setitem__", "UNIDOWNLOADER_HOME",
                    appData.getAbsolutePath());

            PyObject backend = py.getModule("main2");
            backend.callAttr("start_server", 8765);
        } catch (Exception e) {
            android.util.Log.e("UniDownloader", "Could not start Python backend", e);
            stopSelf();
        }
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel channel = new NotificationChannel(
                    CHANNEL_ID, "UniDownloader background engine",
                    NotificationManager.IMPORTANCE_LOW);
            getSystemService(NotificationManager.class).createNotificationChannel(channel);
        }
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        return START_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
