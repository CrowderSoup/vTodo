package com.crowdersoup.vtodo;

import android.net.Uri;
import android.os.Build;
import android.util.Base64;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;

/** Signing in with Antigen in the browser: OpenID Connect's code flow with PKCE. */
final class SignIn {
    /** Where Antigen sends the browser afterwards. It is on this app's list there. */
    private static final String RETURN = "com.crowdersoup.vtodo://signed-in";

    /** Its message is for the person. */
    static final class Refused extends Exception {
        Refused(String why) {
            super(why);
        }
    }

    private SignIn() {}

    static boolean isReturn(Uri address) {
        return address != null && "com.crowdersoup.vtodo".equals(address.getScheme()) && "signed-in".equals(address.getHost());
    }

    /** The page to open. What its answer is checked with goes in the vault, because Android may end the app meanwhile. */
    static Uri start(Vault vault) throws IOException, JSONException, GeneralSecurityException, Refused {
        JSONObject client = read(new Server("GET", Server.ADDRESS + "/api/v1/auth/antigen/").send(null, null));
        String issuer = client.getString("issuer");
        JSONObject addresses = read(new Server("GET", issuer + "/.well-known/openid-configuration").send(null, null));
        String verifier = random();
        JSONObject pending = new JSONObject()
                .put("client", client.getString("client_id"))
                .put("tokens", secure(addresses.getString("token_endpoint")))
                .put("state", random())
                .put("nonce", random())
                .put("verifier", verifier);
        vault.put(Vault.PENDING, pending.toString());
        byte[] challenge = MessageDigest.getInstance("SHA-256").digest(verifier.getBytes(StandardCharsets.US_ASCII));
        return Uri.parse(secure(addresses.getString("authorization_endpoint"))).buildUpon()
                .appendQueryParameter("client_id", pending.getString("client"))
                .appendQueryParameter("redirect_uri", RETURN)
                .appendQueryParameter("response_type", "code")
                .appendQueryParameter("scope", "openid profile email")
                .appendQueryParameter("state", pending.getString("state"))
                .appendQueryParameter("nonce", pending.getString("nonce"))
                .appendQueryParameter("code_challenge", text(challenge))
                .appendQueryParameter("code_challenge_method", "S256")
                .build();
    }

    /** Trades the code in the address for an ID token, and that for this phone's own token, which goes in the vault. */
    static void finish(Vault vault, Uri returned) throws IOException, JSONException, GeneralSecurityException, Refused {
        String kept = vault.get(Vault.PENDING);
        JSONObject pending = kept == null ? null : new JSONObject(kept);
        // Any app can open this address, so one that answers no sign-in of ours changes nothing.
        if (pending == null || !pending.getString("state").equals(returned.getQueryParameter("state"))) {
            throw new Refused("That sign-in is out of date. Try again.");
        }
        vault.remove(Vault.PENDING);
        String code = returned.getQueryParameter("code");
        if (code == null || code.isEmpty()) {
            boolean denied = "access_denied".equals(returned.getQueryParameter("error"));
            throw new Refused(denied ? "Antigen didn't let you sign in to vTodo." : "Antigen couldn't sign you in. Try again.");
        }
        String form = new Uri.Builder()
                .appendQueryParameter("grant_type", "authorization_code")
                .appendQueryParameter("code", code)
                .appendQueryParameter("redirect_uri", RETURN)
                .appendQueryParameter("client_id", pending.getString("client"))
                .appendQueryParameter("code_verifier", pending.getString("verifier"))
                .build().getEncodedQuery();
        JSONObject tokens = read(new Server("POST", pending.getString("tokens")).send(Server.FORM, form));
        JSONObject shown = new JSONObject()
                .put("id_token", tokens.getString("id_token"))
                .put("nonce", pending.getString("nonce"))
                .put("device_name", Build.MODEL);
        JSONObject given = read(new Server("POST", Server.ADDRESS + "/api/v1/auth/antigen/").send(Server.JSON, shown.toString()));
        vault.put(Vault.TOKEN, given.getString("token"));
    }

    /** Signs in with a token that the person made on the website. */
    static void check(Vault vault, String token) throws IOException, GeneralSecurityException, Refused {
        // A header can't have anything else in it, and no token does.
        if (!token.matches("[!-~]+")) throw new Refused("That doesn't look like an API token.");
        Server.Answer answer = new Server("GET", Server.ADDRESS + "/api/v1/workspaces/").with("Authorization", "Token " + token).send(null, null);
        if (answer.status == 401) throw new Refused("vTodo doesn't know that token.");
        if (!answer.isGood()) throw new Refused("Signing in failed (" + answer.status + "). Try again.");
        vault.put(Vault.TOKEN, token);
    }

    private static JSONObject read(Server.Answer answer) throws JSONException, Refused {
        if (answer.isGood()) return new JSONObject(answer.body);
        String said = "";
        try {
            said = new JSONObject(answer.body).optString("detail");
        } catch (JSONException e) {
            // Not vTodo's own answer, so the number has to do.
        }
        throw new Refused(said.isEmpty() ? "Signing in failed (" + answer.status + "). Try again." : said);
    }

    private static String secure(String address) throws Refused {
        if (!address.startsWith("https://")) throw new Refused("Antigen gave an address that isn't safe.");
        return address;
    }

    static String random() {
        byte[] bytes = new byte[32];
        new SecureRandom().nextBytes(bytes);
        return text(bytes);
    }

    private static String text(byte[] bytes) {
        return Base64.encodeToString(bytes, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
    }
}
