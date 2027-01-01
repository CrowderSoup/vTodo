package com.crowdersoup.vtodo;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/** One request over HTTPS, and its answer. */
final class Server {
    static final String ADDRESS = "https://todo.crowder.cloud";

    static final class Answer {
        final int status;
        final String body;

        Answer(int status, String body) {
            this.status = status;
            this.body = body;
        }

        boolean isGood() {
            return status >= 200 && status < 300;
        }
    }

    static final String JSON = "application/json";
    static final String FORM = "application/x-www-form-urlencoded";

    private final HttpURLConnection connection;

    Server(String method, String address) throws IOException {
        connection = (HttpURLConnection) new URL(address).openConnection();
        connection.setRequestMethod(method);
        connection.setConnectTimeout(15_000);
        connection.setReadTimeout(30_000);
        // A redirect would take the token along to wherever it leads.
        connection.setInstanceFollowRedirects(false);
        connection.setRequestProperty("Accept", JSON);
        connection.setRequestProperty("User-Agent", "vtodo-android");
    }

    Server with(String header, String value) {
        connection.setRequestProperty(header, value);
        return this;
    }

    /** Fails when nobody answered. */
    Answer send(String type, String body) throws IOException {
        try {
            if (body != null) {
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", type);
                try (OutputStream out = connection.getOutputStream()) {
                    out.write(body.getBytes(StandardCharsets.UTF_8));
                }
            }
            int status = connection.getResponseCode();
            try (InputStream in = status >= 400 ? connection.getErrorStream() : connection.getInputStream()) {
                return new Answer(status, in == null ? "" : readAll(in));
            }
        } finally {
            connection.disconnect();
        }
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream all = new ByteArrayOutputStream();
        byte[] part = new byte[16_384];
        for (int n = in.read(part); n >= 0; n = in.read(part)) all.write(part, 0, n);
        return all.toString("UTF-8");
    }
}
