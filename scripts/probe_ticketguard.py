#!/usr/bin/env python3
"""TicketGuard / ZTCA-DPoP instrumentation probe.

Per Codex Round 6 findings:
  1. Hook crypto.subtle.generateKey/importKey/exportKey/sign/digest before page JS runs
  2. Hook fetch + XHR + Headers
  3. Hook localStorage/sessionStorage/IndexedDB writes
  4. Filter on /ticket|guard|dpop|ztca|public|key|passport/i
  5. Dump full log on completion

Runs same login as run_login.py but with addInitScript injected. Captures bytes
fed into subtle.sign (= req_sign preimage), public key generation moment,
registration URL, marker cookie ordering.

Output: probe_capture.json next to script.
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/Users/abbey/Desktop/tiktok-web-api")

INIT_SCRIPT = r"""
(() => {
  const log = [];
  const enc = new TextEncoder();
  const dec = new TextDecoder();
  const b64 = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)));
  const b64url = bytes => b64(bytes).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  const hex = bytes => Array.from(new Uint8Array(bytes)).map(x => x.toString(16).padStart(2, "0")).join("");
  const textish = bytes => {
    try {
      const u = new Uint8Array(bytes);
      const s = dec.decode(u);
      return /^[\x09\x0a\x0d\x20-\x7e]{1,2000}$/.test(s) ? s : null;
    } catch { return null; }
  };
  const push = row => {
    row.t = Date.now();
    log.push(row);
  };

  window.__tgLog = log;
  window.__tgDump = () => JSON.stringify(log);

  async function keyId(key) {
    try {
      if (!crypto.subtle || !key) return null;
      if (key.type === "public") {
        const raw = await crypto.subtle.exportKey("raw", key).catch(() => null);
        if (!raw) return { kind: "public-nonextractable", alg: key.algorithm };
        const u = new Uint8Array(raw);
        return {
          kind: "raw-public",
          raw_b64: b64(u),
          x: u.length === 65 ? b64url(u.slice(1, 33)) : null,
          y: u.length === 65 ? b64url(u.slice(33)) : null,
          len: u.length,
        };
      }
      if (key.type === "private") {
        const jwk = await crypto.subtle.exportKey("jwk", key).catch(() => null);
        return jwk ? { kind: "private-jwk-public-part", crv: jwk.crv, x: jwk.x, y: jwk.y, kty: jwk.kty } : { kind: "private-nonextractable", alg: key.algorithm };
      }
    } catch (e) {
      return { error: e.message };
    }
    return { type: key && key.type, alg: key && key.algorithm };
  }

  if (crypto && crypto.subtle) {
    const subtle = crypto.subtle;
    for (const name of ["generateKey", "importKey", "exportKey", "sign", "digest"]) {
      const orig = subtle[name].bind(subtle);
      subtle[name] = async function(...args) {
        const row = { kind: "subtle." + name, args: [] };
        try {
          row.args = args.map(a => {
            if (a instanceof ArrayBuffer || ArrayBuffer.isView(a)) {
              const buf = a.buffer || a;
              return { __bytes: true, len: a.byteLength || a.length, text: textish(buf), hex: hex(buf) };
            }
            if (a && typeof a === "object" && "type" in a && "algorithm" in a) {
              return { __cryptokey: true, keyType: a.type, alg: a.algorithm, ext: a.extractable, usages: a.usages };
            }
            return a;
          });
        } catch (e) { row.arg_error = e.message; }
        let ret;
        try { ret = await orig(...args); }
        catch (e) { row.call_error = e.message; push(row); throw e; }
        try {
          if (name === "generateKey") {
            row.result = { publicKey: await keyId(ret.publicKey), privateKey: await keyId(ret.privateKey) };
          } else if (name === "importKey") {
            row.result = await keyId(ret);
          } else if (name === "exportKey") {
            if (ret instanceof ArrayBuffer) row.result = { len: ret.byteLength, b64: b64(ret), hex: hex(ret) };
            else row.result = ret;
          } else if (name === "sign" || name === "digest") {
            row.result = { len: ret.byteLength, b64: b64(ret), hex: hex(ret) };
          }
        } catch (e) { row.result_error = e.message; }
        push(row);
        return ret;
      };
    }
  }

  const origFetch = window.fetch;
  window.fetch = async function(input, init = {}) {
    const url = typeof input === "string" ? input : (input && input.url);
    const method = (init && init.method) || (input && input.method) || "GET";
    const headers = {};
    try { new Headers((init && init.headers) || (input && input.headers) || {}).forEach((v, k) => headers[k] = v); } catch {}
    let body_preview = null;
    try {
      const b = init && init.body;
      if (typeof b === "string") body_preview = b.slice(0, 1000);
      else if (b instanceof ArrayBuffer || ArrayBuffer.isView(b)) body_preview = "BIN:" + (b.byteLength || b.length);
    } catch {}
    push({ kind: "fetch.request", url: String(url), method, headers, body_preview });
    let resp;
    try { resp = await origFetch.apply(this, arguments); }
    catch (e) { push({ kind: "fetch.error", url: String(url), error: e.message }); throw e; }
    try {
      const clone = resp.clone();
      const rh = {};
      clone.headers.forEach((v, k) => rh[k] = v);
      const body = await clone.text().catch(e => "TEXT_ERR:" + e.message);
      push({ kind: "fetch.response", url: String(url), status: clone.status, headers: rh, body_preview: body.slice(0, 1500) });
    } catch (e) {
      push({ kind: "fetch.response.error", url: String(url), error: e.message });
    }
    return resp;
  };

  const origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method, url) { this.__tg_method = method; this.__tg_url = url; return origOpen.apply(this, arguments); };
  const origSetHeader = XMLHttpRequest.prototype.setRequestHeader;
  XMLHttpRequest.prototype.setRequestHeader = function(k, v) { this.__tg_headers = this.__tg_headers || {}; this.__tg_headers[k] = v; return origSetHeader.apply(this, arguments); };
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(body) {
    push({ kind: "xhr.request", method: this.__tg_method, url: String(this.__tg_url), headers: this.__tg_headers || {}, body_preview: body ? String(body).slice(0, 500) : "" });
    this.addEventListener("loadend", () => {
      const rh = {};
      try { (this.getAllResponseHeaders() || "").split(/\r?\n/).forEach(l => { const i = l.indexOf(":"); if (i > 0) rh[l.slice(0,i).trim().toLowerCase()] = l.slice(i+1).trim(); }); } catch {}
      push({ kind: "xhr.response", url: String(this.__tg_url), status: this.status, headers: rh, response_preview: String(this.responseText || "").slice(0, 1500) });
    });
    return origSend.apply(this, arguments);
  };

  for (const storeName of ["localStorage", "sessionStorage"]) {
    try {
      const store = window[storeName];
      if (!store) continue;
      const origSet = store.setItem.bind(store);
      store.setItem = function(k, v) {
        push({ kind: storeName + ".setItem", key: String(k), value_preview: String(v).slice(0, 1500) });
        return origSet(k, v);
      };
    } catch {}
  }

  if (window.IDBObjectStore) {
    for (const name of ["add", "put"]) {
      const orig = IDBObjectStore.prototype[name];
      IDBObjectStore.prototype[name] = function(value, key) {
        let preview = null;
        try { preview = JSON.stringify(value).slice(0, 1500); } catch { preview = String(value).slice(0, 200); }
        push({ kind: "indexedDB." + name, store: this.name, key: key, value_preview: preview });
        return orig.apply(this, arguments);
      };
    }
  }

  for (const name of ["set", "append"]) {
    const orig = Headers.prototype[name];
    Headers.prototype[name] = function(k, v) {
      if (/ticket|guard|dpop|ztca|public|key|passport/i.test(String(k) + ":" + String(v).slice(0, 50))) {
        push({ kind: "Headers." + name, key: String(k), value_preview: String(v).slice(0, 1500) });
      }
      return orig.apply(this, arguments);
    };
  }
})();
"""


async def _run(username: str, password: str, out_capture: Path, anti_captcha_key: str):
    from playwright.async_api import async_playwright
    from tiktokrapi.auth.captcha import AntiCaptchaSolver
    from tiktokrapi.auth import slider as _slider  # noqa
    captcha_solver = AntiCaptchaSolver(anti_captcha_key)

    UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/147.0.0.0 Safari/537.36"
    )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=UA, viewport={"width": 1280, "height": 800}, locale="en-GB",
        )
        # Inject probe BEFORE any page script
        await context.add_init_script(INIT_SCRIPT)

        page = await context.new_page()
        page.on("console", lambda m: print(f"[con/{m.type}] {m.text[:200]}", flush=True) if m.type == "error" else None)

        print("[probe] navigate login")
        await page.goto(
            "https://www.tiktok.com/login/phone-or-email/email",
            wait_until="networkidle", timeout=60000,
        )
        await asyncio.sleep(8)

        try:
            await page.click("button:has-text('Allow all')", timeout=5000)
            await asyncio.sleep(2)
        except Exception:
            pass

        await page.wait_for_selector("input[name='username']", state="visible", timeout=30000)
        await asyncio.sleep(2)

        print("[probe] fill creds")
        await page.click("input[name='username']")
        await page.type("input[name='username']", username, delay=80)
        await asyncio.sleep(1)
        await page.click("input[type='password']")
        await page.type("input[type='password']", password, delay=80)
        await asyncio.sleep(2)

        try:
            await page.wait_for_selector("button[type='submit']:not([disabled])", timeout=10000)
        except Exception:
            pass
        await page.click("button[type='submit']")
        print("[probe] clicked login")

        # Wait window — even if rate-limited, /passport/web/user/login/ fires
        # and probe captures TicketGuard headers + sign inputs.
        deadline = time.time() + 60
        login_post_seen = False
        while time.time() < deadline:
            await asyncio.sleep(1)
            try:
                seen = await page.evaluate(
                    "() => (window.__tgLog||[]).some(r => r.kind==='fetch.request' && /passport\\/web\\/user\\/login/.test(r.url))"
                )
            except Exception:
                seen = False
            if seen and not login_post_seen:
                print("[probe] saw passport/web/user/login fetch")
                login_post_seen = True
                # Let response complete
                await asyncio.sleep(3)
                break

        # Dump probe log
        try:
            data_str = await page.evaluate("() => window.__tgDump()")
            data = json.loads(data_str)
        except Exception as e:
            print(f"[probe] dump failed: {e}")
            data = []

        out_capture.write_text(json.dumps(data, indent=2))
        print(f"[probe] wrote {len(data)} events → {out_capture}")
        await browser.close()


def main():
    import os
    out = Path(os.environ.get(
        "PROBE_OUT",
        str(Path(__file__).resolve().parent.parent / "probe_capture.json"),
    ))
    asyncio.run(_run(
        username=os.environ["TT_USER"],
        password=os.environ["TT_PASS"],
        out_capture=out,
        anti_captcha_key=os.environ["ANTI_CAPTCHA_KEY"],
    ))


if __name__ == "__main__":
    main()
