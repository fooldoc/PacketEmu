"""Export a single retained HTTP request. This module never sends it."""

import base64
import re
import shlex
from urllib.parse import urlsplit

# The proxy and curl each handle their own connection, framing and proxy auth.
HOP = {
    "connection",
    "content-length",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
TOKEN = re.compile(r"[!#$%&'*+.^_~|0-9a-zA-Z\x60-]+")


def unavailable(row):
    request = row.get("request", {})
    if row.get("protocol") not in ("HTTP", "HTTPS", "gRPC") or "headers" not in request:
        return "仅完整的 HTTP 请求可复制为 cURL"
    if request.get("truncated") and "wire" not in request:
        return "未保留完整请求正文，无法复制 cURL"
    return ""


def detail(row):
    """The base64 original stays in bounded history, outside the web view."""
    request = row.get("request", {})
    return dict(
        row,
        request={k: v for k, v in request.items() if k != "wire"},
        curlError=unavailable(row),
    )


def original(request):
    if "wire" in request:
        return base64.b64decode(request["wire"], validate=True)
    if request.get("encoding") == "base64":
        return base64.b64decode(request["body"], validate=True)
    return request.get("body", "").encode("utf-8")


def curl_command(row):
    if reason := unavailable(row):
        raise ValueError(reason)
    method, url, req = row["method"], row["url"], row["request"]
    if (
        not TOKEN.fullmatch(method)
        or re.search(r"[\x00-\x20\x7f]", url)
        or urlsplit(url).scheme not in ("http", "https")
        or not urlsplit(url).hostname
    ):
        raise ValueError("无法导出该请求方法或 URL")
    # Keep duplicate end-to-end headers and their order. Never treat a header
    # as a file argument, and never let captured text become shell syntax.
    omit = HOP.copy()
    for name, value in req["headers"]:
        if name.lower() == "connection":
            omit.update(x.strip().lower() for x in value.split(","))
    args = ["curl --disable --globoff --path-as-is", "--url " + shlex.quote(url)]
    # A phone may advertise br/zstd even when the local curl only supports
    # gzip. Let curl negotiate its own encodings and decode before printing.
    if any(
        k.lower() == "accept-encoding" and v.strip().lower() not in ("", "identity")
        for k, v in req["headers"]
    ):
        omit.add("accept-encoding")
        args.append("--compressed")
    args.append("--head" if method == "HEAD" else "--request " + shlex.quote(method))
    names = set()
    for name, value in req["headers"]:
        if name.lower() in omit or name.startswith(":"):
            continue
        if not TOKEN.fullmatch(name) or re.search(r"[\x00-\x08\x0a-\x1f\x7f]", value):
            raise ValueError("请求头含有不支持的字符，无法复制 cURL")
        names.add(name.lower())
        args.append("--header " + shlex.quote(name + (": " + value if value else ";")))

    data = original(req)
    if len(data) != req.get("size", len(data)):
        raise ValueError("请求正文长度不完整，无法复制 cURL")
    defaults = ["Accept", "User-Agent"]
    if data or any(k.lower() == "content-length" for k, _ in req["headers"]):
        if method == "HEAD":
            if data:
                raise ValueError("cURL 不支持带正文的 HEAD 请求")
        else:
            defaults += ["Content-Type", "Expect"]
            if len(data) <= 32768 and not re.search(rb"[\x00-\x1f\x7f]", data):
                try:
                    # zsh expands unquoted words starting with '=' as commands.
                    args.append("--data-raw '" + data.decode("utf-8").replace("'", "'\"'\"'") + "'")
                    data = b""
                except UnicodeDecodeError:
                    pass
    for name in defaults:
        if name.lower() not in names:
            args.append("--header " + shlex.quote(name + ":"))
    prefix = ""
    if data:
        encoded = base64.b64encode(data).decode("ascii")
        parts = [encoded[i : i + 4096] for i in range(0, len(encoded), 4096)]
        prefix = "printf '%s' " + " ".join(parts) + " | /usr/bin/base64 --decode | "
        args.append("--data-binary @-")
    return prefix + " ".join(args)
