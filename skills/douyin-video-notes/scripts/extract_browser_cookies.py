# -*- coding: utf-8 -*-
"""从 Chrome / Edge 提取指定域名的 cookie，生成 Netscape 格式 cookies.txt。

背景：抖音网页端接口要求「新鲜 cookie」，而 yt-dlp 在浏览器运行时无法复制
cookie 数据库（yt-dlp#7271，Windows 上表现为 WinError 32 共享冲突）。
本脚本在浏览器**完全退出后**完成提取。

加密说明：Chrome 传统方案为 DPAPI 保护主密钥 + AES-256-GCM 逐条加密（v10/v11）。
若检测到 v20（App-Bound Encryption，Chrome 127+ 部分版本），离线无法解密，
脚本会明确报错而不是静默产出错误的 cookie。

用法：
    python extract_browser_cookies.py --browser chrome --domain douyin \
        --out D:/VideoNotes/config/douyin_cookies.txt
"""
from __future__ import annotations

import argparse
import base64
import ctypes
import shutil
import sqlite3
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

USER_DATA = {
    "chrome": r"AppData\Local\Google\Chrome\User Data",
    "edge": r"AppData\Local\Microsoft\Edge\User Data",
}


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def dpapi_decrypt(data: bytes) -> bytes:
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("CryptUnprotectData 失败（err={0}）".format(ctypes.get_last_error()))
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def find_paths(browser: str):
    root = Path.home() / USER_DATA[browser]
    local_state = root / "Local State"
    profiles = []
    for name in ("Default",):
        for rel in ("Network/Cookies", "Cookies"):
            candidate = root / name / rel
            if candidate.exists():
                profiles.append((name, candidate))
    return root, local_state, profiles


def get_master_key(local_state: Path) -> bytes:
    import json
    data = json.loads(local_state.read_text(encoding="utf-8"))
    osc = data.get("os_crypt", {})
    enc = osc.get("encrypted_key")
    if not enc:
        raise RuntimeError("Local State 中找不到 os_crypt.encrypted_key")
    blob = base64.b64decode(enc)
    if blob[:5] != b"DPAPI":
        raise RuntimeError("主密钥不是 DPAPI 格式，无法离线解密")
    key = dpapi_decrypt(blob[5:])
    if len(key) not in (16, 32):
        raise RuntimeError("主密钥长度异常：{0}".format(len(key)))
    return key


def decrypt_value(key: bytes, value: bytes) -> str:
    if value[:3] in (b"v10", b"v11"):
        try:
            from Crypto.Cipher import AES
        except ImportError:  # noqa: BLE001
            raise RuntimeError("缺少 pycryptodome，无法解密 AES-GCM")
        nonce, payload = value[3:15], value[15:]
        ciphertext, tag = payload[:-16], payload[-16:]
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        return cipher.decrypt_and_verify(ciphertext, tag).decode("utf-8", "replace")
    if value[:3] == b"v20":
        raise RuntimeError("cookie 使用 v20（App-Bound Encryption），离线无法解密")
    return value.decode("utf-8", "replace")


def extract(browser: str, domain: str, out_path: Path) -> dict:
    root, local_state, profiles = find_paths(browser)
    if not local_state.exists():
        raise RuntimeError("找不到 Local State：{0}".format(local_state))
    if not profiles:
        raise RuntimeError("找不到 cookie 数据库，浏览器数据目录：{0}".format(root))

    key = get_master_key(local_state)
    rows_out = []
    stats = {}
    skipped = {"v20": 0, "other": 0}
    for profile_name, db in profiles:
        tmp = Path(tempfile.gettempdir()) / "dv_cookies_{0}.db".format(profile_name)
        try:
            shutil.copy2(db, tmp)
        except PermissionError as exc:
            raise RuntimeError(
                "cookie 数据库被占用，请完全退出 {0}（含后台进程）后重试：{1}".format(
                    browser, exc))
        con = sqlite3.connect(str(tmp))
        try:
            cursor = con.execute(
                "select host_key, path, is_secure, expires_utc, name, encrypted_value "
                "from cookies where host_key like ?", ("%" + domain + "%",))
            for host, path, secure, expires, name, enc in cursor.fetchall():
                raw = bytes(enc)
                try:
                    value = decrypt_value(key, raw)
                except RuntimeError as exc:
                    # v20（App-Bound Encryption）无法离线解密，跳过并计数
                    if "v20" in str(exc):
                        skipped["v20"] += 1
                    else:
                        skipped["other"] += 1
                    continue
                except Exception:  # noqa: BLE001
                    skipped["other"] += 1
                    continue
                rows_out.append((host, path or "/", bool(secure), expires or 0, name, value))
        finally:
            con.close()
        try:
            tmp.unlink()
        except OSError:
            pass
        stats[profile_name] = len(rows_out)

    if not rows_out:
        raise RuntimeError(
            "未找到可解密的「{0}」cookie：v20（App-Bound Encryption）{1} 条、其他失败 {2} 条。\n"
            "Chrome 127+ 新写入的 cookie 使用 v20 加密，无法离线解密。"
            "请改用浏览器扩展导出 cookies.txt（推荐 \"Get cookies.txt LOCALLY\"），"
            "或改用 Firefox（NSS 加密，可离线解密）。".format(
                domain, skipped["v20"], skipped["other"]))

    lines = ["# Netscape HTTP Cookie File",
             "# 由 douyin-video-notes 从 {0} 提取，仅用于访问 {1}".format(browser, domain),
             ""]
    for host, path, secure, expires, name, value in rows_out:
        include_sub = "TRUE" if host.startswith(".") else "FALSE"
        # Chrome 的 expires_utc 是 1601-01-01 起的微秒
        unix_exp = 0
        if expires:
            unix_exp = int(expires / 1000000 - 11644473600)
            if unix_exp < 0:
                unix_exp = 0
        lines.append("\t".join([
            host, include_sub, path, "TRUE" if secure else "FALSE",
            str(unix_exp), name, value,
        ]))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"count": len(rows_out), "out": str(out_path), "by_profile": stats}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", default="chrome", choices=["chrome", "edge"])
    parser.add_argument("--domain", default="douyin")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    try:
        result = extract(args.browser, args.domain, Path(args.out))
    except Exception as exc:  # noqa: BLE001
        print("FAIL: {0}".format(exc))
        return 1
    print("OK: 提取 {0} 条 cookie -> {1}".format(result["count"], result["out"]))
    print("按 profile：{0}".format(result["by_profile"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
