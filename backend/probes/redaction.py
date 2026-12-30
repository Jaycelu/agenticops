from __future__ import annotations

import re


_CLI_SECRET_LINE = re.compile(
    r"(?im)(\b(?:enable\s+secret|password|passwd|secret|community|pre-shared-key|private-key|authentication-key|key-string|tacacs-server\s+key|radius-server\s+key|wpa-psk|encrypted-password)\s+(?:(?:[0-9]|cipher|simple|irreversible-cipher|encrypted|md5|sha\d*)\s+)?)(?!<redacted>)[^\r\n]+"
)

_PATTERNS = (
    re.compile(r"(?is)(-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----).*?(-----END [A-Z0-9 ]*PRIVATE KEY-----)"),
    re.compile(r"(?im)^(\s*(?:authorization)\s*:\s*(?:basic|digest|bearer)\s+)[^\r\n]+"),
    re.compile(r"(?im)^(\s*(?:set-cookie|cookie)\s*:\s*)[^\r\n]+"),
    re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"(?i)\b((?:api_?key|access_?token|auth_?token|refresh_?token|passphrase|token)\s*[=:]\s*)(?!<redacted>)\S+"),
    re.compile(r"(?im)\b(snmp-server\s+community\s+)(?!<redacted>)[^\r\n]+"),
    _CLI_SECRET_LINE,
    re.compile(r"(?i)\b((?:password|passwd|secret|community|pre-shared-key|private-key)\s*[=:]\s*)(?!<redacted>)\S+"),
)


def redact_output(value: str, *, max_bytes: int) -> tuple[str, int, bool]:
    text = value
    redactions = 0
    for index, pattern in enumerate(_PATTERNS):
        if index == 0:
            text, count = pattern.subn(lambda match: f"{match.group(1)}\n<redacted>\n{match.group(2)}", text)
        else:
            text, count = pattern.subn(lambda match: f"{match.group(1)}<redacted>", text)
        redactions += count
    raw = text.encode("utf-8", errors="replace")
    truncated = len(raw) > max_bytes
    if truncated:
        text = raw[:max_bytes].decode("utf-8", errors="ignore") + "\n<truncated>"
    return text, redactions, truncated
