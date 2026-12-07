"""
任务名称
name: iKuuu签到
定时规则
cron: 0 0 8 * * ?
"""
import smtplib
import imaplib
from email import policy
from email.header import decode_header
from email.mime.text import MIMEText
from email.parser import BytesParser
import requests
import re
import json
import os
import datetime
import urllib.parse
from urllib.parse import urlparse
import sys
import time
import base64
from bs4 import BeautifulSoup

LOGIN_ACCOUNTS = [
]

SMTP_PROVIDERS = {
    "163": ("smtp.163.com", 465, "ssl"),
    "126": ("smtp.126.com", 465, "ssl"),
    "qq": ("smtp.qq.com", 465, "ssl"),
    "gmail": ("smtp.gmail.com", 465, "ssl"),
    "yahoo": ("smtp.mail.yahoo.com", 465, "ssl"),
    "outlook": ("smtp-mail.outlook.com", 587, "starttls"),
}

IMAP_PROVIDERS = {
    "163": ("imap.163.com", 993, "ssl"),
    "126": ("imap.126.com", 993, "ssl"),
    "qq": ("imap.qq.com", 993, "ssl"),
    "gmail": ("imap.gmail.com", 993, "ssl"),
    "yahoo": ("imap.mail.yahoo.com", 993, "ssl"),
    "outlook": ("outlook.office365.com", 993, "ssl"),
}

# 添加青龙脚本根目录到Python路径
QL_SCRIPTS_DIR = '/ql/scripts'  # 青龙脚本默认目录
sys.path.append(QL_SCRIPTS_DIR)

# 添加notify可能存在的其他路径
POSSIBLE_PATHS = [
    '/ql',  # 青龙根目录
    '/ql/data/scripts',  # 新版青龙数据目录
    '/ql/scripts/notify',  # 自定义通知目录
    os.path.dirname(__file__)  # 当前脚本目录
]

for path in POSSIBLE_PATHS:
    if os.path.exists(os.path.join(path, 'notify.py')):
        sys.path.append(path)
        break

try:
    from notify import send
except ImportError:
    # print("⚠️ 无法加载通知模块，请检查路径配置")
    send = lambda title, content: None  # 创建空函数防止报错

def normalize_ikuuu_host(value):
    """将用户填写的域名或 URL 标准化为请求使用的 host。"""
    raw_value = str(value or "").strip()
    if not raw_value:
        return ""

    parsed = urlparse(raw_value if "://" in raw_value else f"//{raw_value}")
    if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
        return ""

    host = parsed.hostname
    if not host:
        return ""

    try:
        port = parsed.port
    except ValueError:
        return ""

    normalized_host = host.rstrip(".").lower()
    if not normalized_host or any(char.isspace() for char in normalized_host):
        return ""

    return f"{normalized_host}:{port}" if port else normalized_host


# 默认域名与用户自定义域名
default_ikun_host = "ikuuu.top"
custom_ikun_host = normalize_ikuuu_host(os.getenv("IKUUU_DOMAIN", ""))
ikun_host = custom_ikun_host or default_ikun_host
backup_hosts = ["ikuuu.top", "ikuuu.pw", "ikuuu.one", "ikuuu.nl", "ikuuu.de"]

# 统一的User-Agent
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"

HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "XMLHttpRequest",
    "user-agent": USER_AGENT,
}

PAGE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "user-agent": USER_AGENT,
}

ORIGIN_BODY_RE = re.compile(r'originBody\s*=\s*"([^"]+)"', re.I)
CAPTCHA_ID_RE = re.compile(r"captchaId\s*[:=]\s*['\"]([a-f0-9]{16,})['\"]", re.I)
CAPTCHA_ID_ALT_RE = re.compile(r"captcha_id\s*[:=]\s*['\"]([a-f0-9]{16,})['\"]", re.I)
GT_RE = re.compile(r"\bgt\s*[:=]\s*['\"]([a-f0-9]{16,})['\"]", re.I)
RISK_TYPE_RE = re.compile(r"riskType\s*[:=]\s*['\"]([^'\"]+)['\"]", re.I)
HIDDEN_INPUT_RE = re.compile(r"<input[^>]+type=[\"']hidden[\"'][^>]*>", re.I)
NAME_RE = re.compile(r"name=[\"']([^\"']+)[\"']", re.I)
VALUE_RE = re.compile(r"value=[\"']([^\"']*)[\"']", re.I)
META_CSRF_RE = re.compile(r"<meta[^>]+name=[\"']csrf-token[\"'][^>]*content=[\"']([^\"']+)[\"']", re.I)
CAPTCHA_RE = re.compile(r"captcha|验证码|recaptcha|hcaptcha|geetest|initgeetest|captcha_result", re.I)
EMAIL_CODE_CONTEXT_RE = re.compile(
    r"ikuuu|登录[^\n]{0,20}验证码|邮箱[^\n]{0,20}验证码|"
    r"verification\s*code|email\s*code|login\s*code",
    re.I,
)
EMAIL_CODE_PATTERNS = (
    re.compile(
        r"(?:验证码|verification\s*code|email\s*code|login\s*code)"
        r"[^0-9]{0,40}([0-9]{8})(?![0-9])",
        re.I,
    ),
    re.compile(r"(?<![0-9])([0-9]{8})(?![0-9])"),
)


def _env_bool(*names, default=False):
    for name in names:
        value = os.getenv(name)
        if value is not None:
            return str(value).strip().lower() in ('1', 'true', 'yes', 'on')
    return default


def _env_int(names, default):
    for name in names:
        value = os.getenv(name)
        if value is not None and str(value).strip() != '':
            try:
                return int(str(value).strip())
            except Exception:
                return default
    return default


def infer_mail_provider(address):
    domain = address.rsplit("@", 1)[-1].lower() if "@" in address else ""
    if domain == "163.com":
        return "163"
    if domain == "126.com":
        return "126"
    if domain in ("qq.com", "foxmail.com"):
        return "qq"
    if domain in ("gmail.com", "googlemail.com"):
        return "gmail"
    if domain in ("yahoo.com", "yahoo.com.cn"):
        return "yahoo"
    if domain in ("outlook.com", "hotmail.com", "live.com", "msn.com"):
        return "outlook"
    return "custom"


def parse_recipients(value):
    return [item for item in re.split(r"[,;\s]+", value or "") if item]


def smtp_settings(address):
    provider = os.getenv("MAIL_PROVIDER", "auto").strip().lower()
    if provider == "auto":
        provider = infer_mail_provider(address)
    defaults = SMTP_PROVIDERS.get(provider, ("", 465, "ssl"))
    host = os.getenv("SMTP_HOST", "").strip() or defaults[0]
    port = int(os.getenv("SMTP_PORT", "").strip() or defaults[1])
    security = os.getenv("SMTP_SECURITY", "").strip().lower() or defaults[2]
    if not host:
        raise RuntimeError("自定义 SMTP 必须填写 SMTP_HOST")
    if security not in ("ssl", "starttls", "plain"):
        raise RuntimeError("SMTP_SECURITY 必须是 ssl、starttls 或 plain")
    return host, port, security


def _decode_mime_header(value):
    decoded = []
    for item, charset in decode_header(value or ""):
        if isinstance(item, bytes):
            decoded.append(item.decode(charset or "utf-8", errors="replace"))
        else:
            decoded.append(str(item))
    return "".join(decoded)


def _message_text(message):
    parts = []
    messages = message.walk() if message.is_multipart() else (message,)
    for part in messages:
        if part.get_content_disposition() == "attachment":
            continue
        content_type = part.get_content_type()
        if content_type not in ("text/plain", "text/html"):
            continue
        try:
            content = part.get_content()
        except Exception:
            payload = part.get_payload(decode=True) or b""
            content = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        if content_type == "text/html":
            content = BeautifulSoup(content, "html.parser").get_text(" ")
        parts.append(str(content))
    return "\n".join(parts)


def extract_login_email_code(raw_message):
    try:
        message = BytesParser(policy=policy.default).parsebytes(raw_message)
    except Exception:
        return None
    subject = _decode_mime_header(message.get("Subject", ""))
    text = subject + "\n" + _message_text(message)
    if not EMAIL_CODE_CONTEXT_RE.search(text):
        return None
    for pattern in EMAIL_CODE_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def imap_settings(account_email, mailbox_password):
    imap_user = os.getenv("IKUUU_IMAP_USER", "").strip() or account_email
    provider = os.getenv("IKUUU_IMAP_PROVIDER", "auto").strip().lower()
    if provider == "auto":
        provider = infer_mail_provider(imap_user)
    defaults = IMAP_PROVIDERS.get(provider, ("", 993, "ssl"))
    host = os.getenv("IKUUU_IMAP_HOST", "").strip() or defaults[0]
    port = int(os.getenv("IKUUU_IMAP_PORT", "").strip() or defaults[1])
    security = os.getenv("IKUUU_IMAP_SECURITY", "").strip().lower() or defaults[2]
    if not host:
        raise RuntimeError("自定义 IMAP 必须填写 IKUUU_IMAP_HOST")
    if security not in ("ssl", "starttls", "plain"):
        raise RuntimeError("IKUUU_IMAP_SECURITY 必须是 ssl、starttls 或 plain")

    if not imap_user or not mailbox_password:
        raise RuntimeError("账号配置中未提供邮箱密码或授权码")
    return imap_user, mailbox_password, host, port, security


def _connect_imap(account_email, mailbox_password):
    username, password, host, port, security = imap_settings(
        account_email,
        mailbox_password,
    )
    if security == "ssl":
        client = imaplib.IMAP4_SSL(host, port, timeout=30)
    else:
        client = imaplib.IMAP4(host, port, timeout=30)
        if security == "starttls":
            client.starttls()
    client.login(username, password)
    folder = os.getenv("IKUUU_IMAP_FOLDER", "INBOX").strip() or "INBOX"
    status, _ = client.select(folder, readonly=True)
    if status != "OK":
        client.logout()
        raise RuntimeError(f"无法打开 IMAP 邮箱目录: {folder}")
    return client


def _imap_message_timestamp(fetch_item):
    if not isinstance(fetch_item, tuple) or not fetch_item:
        return None
    metadata = fetch_item[0]
    try:
        parsed = imaplib.Internaldate2tuple(metadata)
        return time.mktime(parsed) if parsed else None
    except Exception:
        return None


def _latest_imap_uid(client):
    status, data = client.uid("search", None, "ALL")
    if status != "OK" or not data:
        return None
    message_ids = data[0].split()
    return message_ids[-1] if message_ids else b"0"


def _newer_imap_uids(message_ids, after_uid):
    if after_uid is None:
        return message_ids[-30:]
    try:
        checkpoint = int(after_uid)
    except (TypeError, ValueError):
        return message_ids[-30:]
    newer = []
    for message_id in message_ids:
        try:
            if int(message_id) > checkpoint:
                newer.append(message_id)
        except (TypeError, ValueError):
            continue
    return newer


def prepare_login_email_code_lookup(account_email, mailbox_password):
    client = None
    try:
        print("  [邮箱验证] 正在连接 IMAP 并记录本次登录前的邮件状态", flush=True)
        client = _connect_imap(account_email, mailbox_password)
        checkpoint = _latest_imap_uid(client)
        if checkpoint is None:
            raise RuntimeError("无法读取 IMAP 邮件列表")
        print("  [邮箱验证] IMAP 预检查完成，将只读取本次登录后新到的邮件", flush=True)
        return checkpoint, None
    except Exception as e:
        return None, f"邮箱验证预检查失败: {e}"
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass


def find_recent_email_code(client, requested_at, after_uid=None):
    status, data = client.uid("search", None, "ALL")
    if status != "OK" or not data:
        return None
    message_ids = _newer_imap_uids(data[0].split(), after_uid)
    for message_id in reversed(message_ids):
        status, fetched = client.uid("fetch", message_id, "(RFC822 INTERNALDATE)")
        if status != "OK" or not fetched:
            continue
        record = next((item for item in fetched if isinstance(item, tuple)), None)
        if not record or len(record) < 2:
            continue
        received_at = _imap_message_timestamp(record)
        if received_at is not None and received_at < requested_at - 15:
            continue
        code = extract_login_email_code(record[1])
        if code:
            return code
    return None


def wait_for_login_email_code(account_email, mailbox_password, requested_at, after_uid=None):
    timeout_seconds = _env_int(["IKUUU_EMAIL_CODE_TIMEOUT_SECONDS"], 120)
    poll_interval = _env_int(["IKUUU_EMAIL_CODE_POLL_INTERVAL_SECONDS"], 2)
    started_at = time.time()
    deadline = started_at + max(1, timeout_seconds)
    client = None
    attempt = 0
    try:
        print("  [邮箱验证] 正在连接 IMAP 等待登录验证码", flush=True)
        client = _connect_imap(account_email, mailbox_password)
        print(
            f"  [邮箱验证] IMAP 已连接，每 {max(1, poll_interval)} 秒检查本次登录的新邮件",
            flush=True,
        )
        while time.time() < deadline:
            attempt += 1
            elapsed = int(time.time() - started_at)
            print(f"  [邮箱验证] 第 {attempt} 次检查新邮件（已等待 {elapsed} 秒）", flush=True)
            try:
                status, _ = client.noop()
                if status != "OK":
                    print("  [邮箱验证] IMAP 刷新未确认，继续查询邮件列表", flush=True)
            except Exception as e:
                print(f"  [邮箱验证] IMAP 刷新失败，继续查询：{e}", flush=True)
            code = find_recent_email_code(client, requested_at, after_uid)
            if code:
                print("  [邮箱验证] 已读取到本次登录验证码，准备提交", flush=True)
                return code, None
            time.sleep(max(1, poll_interval))
        return None, f"等待邮箱验证码超时（{timeout_seconds}秒）"
    except Exception as e:
        return None, f"读取邮箱验证码失败: {e}"
    finally:
        if client is not None:
            try:
                client.logout()
            except Exception:
                pass

def send_smtp_mail(subject, content):
    mail_user = os.getenv("MAIL_USER", "").strip()
    mail_pass = os.getenv("MAIL_PASS", "")
    recipients = parse_recipients(os.getenv("MAIL_TO", ""))
    smtp_username = os.getenv("SMTP_USERNAME", "").strip() or mail_user
    if not mail_user or not mail_pass or not recipients:
        raise RuntimeError("MAIL_USER / MAIL_PASS / MAIL_TO 未完整配置")

    host, port, security = smtp_settings(mail_user)
    msg = MIMEText(content, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = mail_user
    msg["To"] = ", ".join(recipients)

    if security == "ssl":
        with smtplib.SMTP_SSL(host, port, timeout=30) as server:
            server.login(smtp_username, mail_pass)
            server.send_message(msg, from_addr=mail_user, to_addrs=recipients)
    else:
        with smtplib.SMTP(host, port, timeout=30) as server:
            if security == "starttls":
                server.ehlo()
                server.starttls()
                server.ehlo()
            server.login(smtp_username, mail_pass)
            server.send_message(msg, from_addr=mail_user, to_addrs=recipients)


def get_login_opts():
    enabled = _env_bool('IKUUU_CAPTCHA_SOLVER_ENABLED', 'CAPTCHA_SOLVER_ENABLED', default=True)
    provider = os.getenv('IKUUU_CAPTCHA_PROVIDER') or os.getenv('CAPTCHA_PROVIDER') or 'capsolver'
    fallback_provider = os.getenv('IKUUU_CAPTCHA_FALLBACK_PROVIDER') or os.getenv(
        'CAPTCHA_FALLBACK_PROVIDER') or 'anticaptcha'
    timeout_seconds = _env_int(['IKUUU_CAPTCHA_TIMEOUT_SECONDS', 'CAPTCHA_TIMEOUT_SECONDS'], 120)
    poll_interval_seconds = _env_int(['IKUUU_CAPTCHA_POLL_INTERVAL_SECONDS', 'CAPTCHA_POLL_INTERVAL_SECONDS'], 3)
    remember_me = os.getenv('IKUUU_REMEMBER_ME')
    if remember_me is None:
        remember_me = 'off'
    two_fa_code = os.getenv('IKUUU_2FA_CODE') or os.getenv('TWO_FA_CODE') or ''
    ignore_captcha = _env_bool('IKUUU_IGNORE_CAPTCHA', 'IGNORE_CAPTCHA', default=False)

    return {
        'ignore_captcha': ignore_captcha,
        'two_fa_code': two_fa_code,
        'remember_me': remember_me,
        'captcha_result': {},
        'captcha_solver': {
            'enabled': enabled,
            'provider': provider,
            'fallback_provider': fallback_provider,
            'timeout_seconds': timeout_seconds,
            'poll_interval_seconds': poll_interval_seconds,
        }
    }


def extract_origin_body(html):
    if not html:
        return None
    match = ORIGIN_BODY_RE.search(html)
    if not match:
        return None
    try:
        return base64.b64decode(match.group(1)).decode('utf-8', errors='ignore')
    except Exception:
        return None


def extract_hidden_inputs(html):
    tokens = {}
    if not html:
        return tokens
    for match in HIDDEN_INPUT_RE.findall(html):
        name_match = NAME_RE.search(match)
        value_match = VALUE_RE.search(match)
        if not name_match:
            continue
        tokens[name_match.group(1)] = value_match.group(1) if value_match else ''
    return tokens


def extract_csrf_token(html):
    if not html:
        return None
    meta = META_CSRF_RE.search(html)
    return meta.group(1) if meta else None


def extract_geetest_params(html):
    if not html:
        return None, {}
    captcha_id = None
    for regex in (CAPTCHA_ID_RE, CAPTCHA_ID_ALT_RE, GT_RE):
        match = regex.search(html)
        if match:
            captcha_id = match.group(1)
            break
    init_params = {}
    risk = RISK_TYPE_RE.search(html)
    if risk:
        init_params['riskType'] = risk.group(1)
    return captcha_id, init_params


def get_captcha_api_key(provider, solver_cfg=None):
    if provider == 'capsolver':
        return os.getenv('IKUUU_CAPSOLVER_API_KEY') or os.getenv('CAPSOLVER_API_KEY')
    if provider == 'anticaptcha':
        return os.getenv('IKUUU_ANTICAPTCHA_API_KEY') or os.getenv('ANTICAPTCHA_API_KEY')
    return None


def solve_captcha_capsolver(base_url, captcha_id, solver_cfg, stats=None):
    api_key = get_captcha_api_key('capsolver', solver_cfg)
    if not api_key:
        return None, '缺少 CAPSOLVER_API_KEY'
    create_url = 'https://api.capsolver.com/createTask'
    result_url = 'https://api.capsolver.com/getTaskResult'
    payload = {
        'clientKey': api_key,
        'task': {
            'type': 'GeeTestTaskProxyLess',
            'websiteURL': base_url + '/auth/login',
            'captchaId': captcha_id,
        }
    }
    try:
        resp = requests.post(create_url, json=payload, timeout=30)
        data = resp.json()
    except Exception as e:
        return None, f'CapSolver createTask异常: {repr(e)}'
    if data.get('errorId', 0) != 0:
        return None, f"CapSolver createTask失败: {data.get('errorDescription', '')}"
    task_id = data.get('taskId')
    if not task_id:
        return None, 'CapSolver 未返回 taskId'

    timeout_seconds = int(solver_cfg.get('timeout_seconds', 120))
    poll_interval_seconds = int(solver_cfg.get('poll_interval_seconds', 3))
    start = time.time()
    while time.time() - start < timeout_seconds:
        time.sleep(max(poll_interval_seconds, 1))
        try:
            resp = requests.post(result_url, json={'clientKey': api_key, 'taskId': task_id}, timeout=30)
            data = resp.json()
        except Exception as e:
            return None, f'CapSolver getTaskResult异常: {repr(e)}'
        if data.get('errorId', 0) != 0:
            error_code = data.get('errorCode') or '未提供'
            print(
                f"  [验证码] CapSolver 任务失败，taskId={task_id}，errorCode={error_code}",
                flush=True,
            )
            description = data.get('errorDescription') or '未提供错误描述'
            return None, f"CapSolver getTaskResult失败 ({error_code}): {description}"
        if data.get('status') == 'ready':
            return data.get('solution'), None
    return None, 'CapSolver 解码超时'


def solve_captcha_anticaptcha(base_url, captcha_id, init_params, solver_cfg):
    api_key = get_captcha_api_key('anticaptcha', solver_cfg)
    if not api_key:
        return None, '缺少 ANTICAPTCHA_API_KEY'
    create_url = 'https://api.anti-captcha.com/createTask'
    result_url = 'https://api.anti-captcha.com/getTaskResult'
    task = {
        'type': 'GeeTestTaskProxyless',
        'websiteURL': base_url + '/auth/login',
        'gt': captcha_id,
        'version': 4,
    }
    if init_params:
        task['initParameters'] = init_params
    try:
        resp = requests.post(create_url, json={'clientKey': api_key, 'task': task}, timeout=30)
        data = resp.json()
    except Exception as e:
        return None, f'Anti-Captcha createTask异常: {repr(e)}'
    if data.get('errorId', 0) != 0:
        return None, f"Anti-Captcha createTask失败: {data.get('errorDescription', '')}"
    task_id = data.get('taskId')
    if not task_id:
        return None, 'Anti-Captcha 未返回 taskId'

    timeout_seconds = int(solver_cfg.get('timeout_seconds', 120))
    poll_interval_seconds = int(solver_cfg.get('poll_interval_seconds', 3))
    start = time.time()
    while time.time() - start < timeout_seconds:
        time.sleep(max(poll_interval_seconds, 1))
        try:
            resp = requests.post(result_url, json={'clientKey': api_key, 'taskId': task_id}, timeout=30)
            data = resp.json()
        except Exception as e:
            return None, f'Anti-Captcha getTaskResult异常: {repr(e)}'
        if data.get('errorId', 0) != 0:
            return None, f"Anti-Captcha getTaskResult失败: {data.get('errorDescription', '')}"
        if data.get('status') == 'ready':
            return data.get('solution'), None
    return None, 'Anti-Captcha 解码超时'


def solve_geetest_v4(base_url, captcha_id, init_params, solver_cfg, stats=None):
    providers = []
    primary = solver_cfg.get('provider', 'capsolver')
    fallback = solver_cfg.get('fallback_provider')
    if primary:
        providers.append(primary)
    if fallback and fallback not in providers:
        providers.append(fallback)

    attempted = 0
    last_err = None
    for provider in providers:
        if provider in ('capsolver', 'anticaptcha') and not get_captcha_api_key(provider, solver_cfg):
            continue
        attempted += 1
        print(f"  [验证码] 正在提交 {provider} 解码任务", flush=True)
        if provider == 'capsolver':
            solution, err = solve_captcha_capsolver(base_url, captcha_id, solver_cfg, stats=stats)
        elif provider == 'anticaptcha':
            solution, err = solve_captcha_anticaptcha(base_url, captcha_id, init_params, solver_cfg)
        else:
            solution, err = None, f'未知captcha provider: {provider}'
        if solution:
            print(f"  [验证码] {provider} 已返回解码结果", flush=True)
            return solution, None
        print(f"  [验证码] {provider} 未完成解码", flush=True)
        last_err = err or ''

    if attempted == 0:
        return None, '未配置验证码服务API Key'
    return None, last_err or 'captcha solve failed'


def get_captcha_info():
    enabled = os.getenv("IKUUU_CAPTCHA_SOLVER_ENABLED", "0") == "1"
    provider = os.getenv("IKUUU_CAPTCHA_PROVIDER", "capsolver")

    if not enabled:
        return None  # 不显示

    if provider == "capsolver":
        api_key = os.getenv("IKUUU_CAPSOLVER_API_KEY") or os.getenv("CAPSOLVER_API_KEY")
        if not api_key:
            return "已使用 capsolver | 未配置API Key"

        try:
            resp = requests.post(
                "https://api.capsolver.com/getBalance",
                json={"clientKey": api_key},
                timeout=15
            )
            data = resp.json()

            if data.get("errorId", 0) != 0:
                return "已使用 capsolver | 余额获取失败"

            balance = data.get("balance")
            if balance is None:
                return "已使用 capsolver | 余额未知"

            return f"已使用 capsolver | 剩余余额 ${balance:.4f}"
        except:
            return "已使用 capsolver | 余额获取异常"

    elif provider == "anticaptcha":
        return "已使用 anticaptcha"  # 这个接口你暂时没写余额查询

    return f"已使用 {provider}"


def get_captcha_provider_only():
    enabled = os.getenv("IKUUU_CAPTCHA_SOLVER_ENABLED", "0") == "1"
    if not enabled:
        return None

    provider = os.getenv("IKUUU_CAPTCHA_PROVIDER", "capsolver")
    return f"已使用 {provider}"


def detect_captcha(html):
    return bool(html and CAPTCHA_RE.search(html))


def is_already_checked_in(msg):
    if not msg:
        return False
    low = str(msg).lower()
    patterns = ['已签到', '已经签到', '已簽到', '已签', '已簽', '已打卡', 'already']
    return any(p in str(msg) for p in patterns) or 'already' in low


def build_login_body(base_url, email, password, login_opts, session):
    body = {
        'email': email,
        'password': password,
        'passwd': password,
        'phase': 'password',
    }
    try:
        host = urlparse(base_url).netloc
        if host:
            body['host'] = host
    except Exception:
        pass
    two_fa_code = login_opts.get('two_fa_code')
    if two_fa_code:
        body['code'] = two_fa_code

    captcha_result = login_opts.get('captcha_result')
    if isinstance(captcha_result, dict) and captcha_result:
        body['captcha_result'] = json.dumps(captcha_result, separators=(',', ':'))
        for key, value in captcha_result.items():
            body[f'captcha_result[{key}]'] = value

    remember_me = str(login_opts.get('remember_me') or '').strip().lower()
    if remember_me not in ('', 'off', '0', 'false', 'no'):
        body['remember_me'] = remember_me

    login_page_html = ''
    login_page_url = None
    try:
        print("  [登录] 正在加载登录页面", flush=True)
        page_resp = session.get(
            base_url + '/auth/login',
            headers=PAGE_HEADERS,
            timeout=12,
            allow_redirects=True,
        )
        page_resp.raise_for_status()
        login_page_html = page_resp.text or ''
        login_page_url = page_resp.url
        print("  [登录] 登录页面加载完成", flush=True)
    except Exception as e:
        return None, base_url, f'登录页面加载失败: {e}'

    body['pageLoadedAt'] = int(time.time() * 1000)

    analysis_html = extract_origin_body(login_page_html) or login_page_html
    post_base_url = base_url
    if login_page_url:
        login_page_domain = normalize_url_as_base(login_page_url)
        if login_page_domain and login_page_domain != base_url:
            post_base_url = login_page_domain

    if analysis_html:
        hidden = extract_hidden_inputs(analysis_html)
        if hidden:
            body.update(hidden)
        csrf = extract_csrf_token(analysis_html)
        if csrf and '_token' not in body:
            body['_token'] = csrf
        if detect_captcha(analysis_html) and not (isinstance(captcha_result, dict) and captcha_result):
            print("  [验证码] 检测到 GeeTest，开始解码", flush=True)
            if login_opts.get('ignore_captcha'):
                return None, post_base_url, '登录页面包含验证码(GeeTest)，已配置忽略但服务端通常会拒绝'
            solver_cfg = login_opts.get('captcha_solver', {}) or {}
            if not solver_cfg.get('enabled'):
                return None, post_base_url, '登录页面包含验证码(GeeTest)，未启用解码服务'
            captcha_id, init_params = extract_geetest_params(analysis_html)
            if not captcha_id:
                return None, post_base_url, '检测到验证码，但未能解析 captchaId'
            solution, err = solve_geetest_v4(post_base_url, captcha_id, init_params, solver_cfg)
            if not solution:
                return None, post_base_url, '验证码解码失败: ' + (err or '')
            body['captcha_result'] = json.dumps(solution, separators=(',', ':'))
            for key, value in solution.items():
                body[f'captcha_result[{key}]'] = value

    return body, post_base_url, None


def login_response_authenticated(login_data):
    return login_data.get('ret') == 1 or login_data.get('phase') == 'authenticated'


def submit_login_request(session, base_url, body):
    phase = body.get('phase', 'unknown')
    print(f"  [登录] 正在提交 {phase} 阶段请求", flush=True)
    response = session.post(
        base_url + '/auth/login',
        data=body,
        headers={
            **HEADERS,
            'Origin': base_url,
            'Referer': base_url + '/auth/login',
        },
        timeout=20,
        allow_redirects=True,
    )
    print(f"  [登录] {phase} 阶段响应状态码: {response.status_code}", flush=True)
    if response.status_code == 405 or '405 Not Allowed' in (response.text or ''):
        return None, '登录被拒绝(405)'
    if response.status_code != 200:
        return None, f"登录失败（状态码{response.status_code}）"
    try:
        login_data = response.json()
        response_phase = login_data.get('phase') if isinstance(login_data, dict) else None
        if response_phase:
            print(f"  [登录] 服务端进入 {response_phase} 阶段", flush=True)
        return login_data, None
    except (ValueError, json.JSONDecodeError):
        return None, '登录响应解析失败'


def normalize_url_as_base(value):
    if not value:
        return None
    try:
        parsed = urlparse(value.strip())
        if parsed.scheme and parsed.netloc:
            return f'{parsed.scheme}://{parsed.netloc.lower().rstrip(".")}'
    except Exception:
        return None
    return None


def get_accounts():
    """
    获取账户列表，优先使用硬编码账户，其次使用环境变量
    """
    accounts = []

    # 方法1: 检查硬编码账户
    if LOGIN_ACCOUNTS and len(LOGIN_ACCOUNTS) > 0:
        for account in LOGIN_ACCOUNTS:
            if len(account) == 2:
                accounts.append((account[0], account[1], ""))
            elif len(account) >= 3:
                accounts.append((account[0], account[1], account[2]))
    else:
        # 方法2: 检查环境变量
        account_str = os.getenv('ACCOUNTS')
        if account_str and account_str.strip():
            print("🔧 使用环境变量账户")
            for line in account_str.strip().splitlines():
                line = line.strip()
                if line and ':' in line:
                    fields = line.split(':', 2)
                    email = fields[0].strip()
                    password = fields[1].strip()
                    mailbox_password = fields[2].strip() if len(fields) == 3 else ""
                    if email and password:
                        accounts.append((email, password, mailbox_password))
                    else:
                        print("⚠️ 忽略一行缺少账号邮箱或 iKuuu 密码的配置")
                elif line:
                    print("⚠️ 忽略一行格式无效的账户配置")
        else:
            print("❌ 未找到任何账户配置（配置LOGIN_ACCOUNTS和环境变量均为空）")
            return None

    print(f"📋 找到 {len(accounts)} 个账户")
    return accounts


def extract_domains_from_content(content):
    """
    从网页内容中提取可用域名
    """
    domains = []

    # 多种域名提取模式
    patterns = [
        # 匹配 <h2>新域名: xxx.com</h2> 或类似格式
        r'<h[1-6][^>]*>.*?(?:域名|domain|新域名|最新域名)[：:]\s*([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})',
        # 匹配JavaScript中的跳转域名
        r'(?:location\.href|window\.location)\s*=\s*["\']https?://([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})',
        # 匹配登录链接
        r'https?://([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})/auth/login',
        # 匹配任何完整的链接
        r'https?://([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})',
        # 匹配文本中的域名描述
        r'(?:域名|domain|网址|地址)[：:\s]*([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})',
        # 匹配ikuuu相关域名
        r'(ikuuu\.[a-zA-Z0-9.-]+)',
    ]

    for pattern in patterns:
        matches = re.findall(pattern, content, re.IGNORECASE | re.MULTILINE)
        for match in matches:
            domain = match.strip().lower()
            # 过滤掉明显不是域名的内容
            if (domain and
                    '.' in domain and
                    not domain.startswith('.') and
                    not domain.endswith('.') and
                    len(domain) > 3 and
                    len(domain) < 50 and
                    not any(char in domain for char in [' ', '\n', '\t', '<', '>', '"', "'"])):
                domains.append(domain)

    # 去重并返回
    return list(set(domains))


def get_available_domains_from_old_domain(old_domain):
    """
    从旧域名页面获取新的可用域名
    """
    available_domains = []

    try:
        print(f"🔍 从域名 {old_domain} 获取新域名信息...")
        response = requests.get(f"https://{old_domain}/",
                                headers={"User-Agent": USER_AGENT},
                                timeout=15,
                                allow_redirects=True)

        if response.status_code == 200:
            content = response.text

            # 检查是否包含域名变更信息
            change_indicators = [
                '官网域名已更改', 'Domain deprecated', '域名已更新',
                '新域名', '最新域名', '域名变更', '网站已迁移'
            ]

            has_change_info = any(indicator in content for indicator in change_indicators)

            if has_change_info:
                print("✅ 检测到域名变更通知")
                domains = extract_domains_from_content(content)
                available_domains.extend(domains)
            else:
                print("ℹ️ 未检测到域名变更通知，但尝试解析可能的域名")
                domains = extract_domains_from_content(content)
                # 只保留ikuuu相关域名
                ikuuu_domains = [d for d in domains if 'ikuuu' in d]
                available_domains.extend(ikuuu_domains)

        else:
            print(f"⚠️ 域名 {old_domain} 返回状态码: {response.status_code}")

    except requests.exceptions.Timeout:
        print(f"⏰ 域名 {old_domain} 请求超时")
    except requests.exceptions.ConnectionError:
        print(f"🔌 域名 {old_domain} 连接失败")
    except Exception as e:
        print(f"❌ 检查域名 {old_domain} 时出错: {e}")

    return available_domains


def get_latest_ikun_host():
    """
    获取最新可用域名
    """
    # 首先检查当前域名
    test_url = f"https://{ikun_host}/"
    try:
        response = requests.get(test_url, headers={"User-Agent": USER_AGENT}, timeout=10)
        if response.status_code == 200:
            # 检查是否有域名变更通知
            change_indicators = [
                '官网域名已更改', 'Domain deprecated', '域名已更新',
                '新域名', '最新域名', '域名变更'
            ]

            if any(indicator in response.text for indicator in change_indicators):
                print("🔄 检测到域名变更通知，正在提取新域名...")
                domains = extract_domains_from_content(response.text)

                # 优先返回ikuuu相关域名
                for domain in domains:
                    if 'ikuuu' in domain and domain != ikun_host:
                        print(f"🎯 找到新域名: {domain}")
                        return domain

                # 如果没有ikuuu域名，返回第一个有效域名
                if domains:
                    print(f"🎯 找到域名: {domains[0]}")
                    return domains[0]

                print("⚠️ 检测到域名变更但无法提取新域名")
                return None
            else:
                print("✅ 当前域名正常")
                return None
    except Exception as e:
        print(f"🔍 当前域名检测异常: {e}")

    return None


def update_self_host(new_host):
    """
    更新脚本中的域名
    """
    script_path = os.path.abspath(__file__)
    try:
        with open(script_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        updated = False
        for i, line in enumerate(lines):
            if line.strip().startswith("default_ikun_host = "):
                lines[
                    i] = f'default_ikun_host = "{new_host}"  # 自动更新于{datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n'
                updated = True
                break

        if updated:
            with open(script_path, "w", encoding="utf-8") as f:
                f.writelines(lines)
            print(f"✅ 脚本已更新至域名: {new_host}")
            return True
        else:
            print("⚠️ 未找到域名配置行，无法自动更新")
            return False
    except Exception as e:
        print(f"⚠️ 域名更新失败: {e}")
        return False


def is_login_page_content(content):
    html = extract_origin_body(content or "") or (content or "")
    has_email = bool(re.search(r'name=["\']email["\']', html, re.I))
    has_password = bool(re.search(r'name=["\']password["\']', html, re.I))
    has_login_handler = '/auth/login' in html and (
        'submitLogin' in html or '<form' in html.lower()
    )
    return has_email and has_password and has_login_handler


def test_host_reachable(host):
    """
    测试域名是否可达
    """
    try:
        print(f"🔗 测试域名: {host}")
        response = requests.get(f"https://{host}/auth/login",
                                headers={"User-Agent": USER_AGENT},
                                timeout=10,
                                allow_redirects=True)
        if response.status_code == 200 and is_login_page_content(response.text):
            print(f"✅ 域名 {host} 登录页可用")
            return True
        if response.status_code == 200:
            print(f"⚠️ 域名 {host} 返回域名公告页，不是登录页")
            return False
        else:
            print(f"⚠️ 域名 {host} 返回状态码: {response.status_code}")
            return False
    except Exception as e:
        print(f"❌ 域名 {host} 不可用: {e}")
        return False


def find_working_domain():
    """
    寻找可用的域名
    """
    global ikun_host

    # 1. 首先检查用户自定义域名或当前域名
    if custom_ikun_host:
        print(f"🧭 自定义域名: {custom_ikun_host}")
    print(f"🏠 当前域名: {ikun_host}")
    if test_host_reachable(ikun_host):
        return ikun_host

    # 2. 优先测试已知备用域名，避免旧域名公告页被误判为登录站点。
    print("🔄 测试备用域名列表...")
    for host in backup_hosts:
        if host != ikun_host and test_host_reachable(host):
            print(f"🎉 备用域名可用: {host}")
            ikun_host = host
            return host

    # 3. 从当前域名和备用域名中获取新域名信息
    all_domains_to_check = list(dict.fromkeys([ikun_host] + backup_hosts))
    discovered_domains = []

    for domain in all_domains_to_check:
        new_domains = get_available_domains_from_old_domain(domain)
        discovered_domains.extend(new_domains)

    # 去重
    discovered_domains = list(dict.fromkeys(discovered_domains))
    print(f"🔍 发现的域名: {discovered_domains}")

    # 4. 测试发现的域名
    for domain in discovered_domains:
        if domain != ikun_host and test_host_reachable(domain):
            print(f"🎉 找到可用域名: {domain}")
            ikun_host = domain
            # 尝试更新脚本
            update_self_host(domain)
            return domain

    # 5. 都不可用
    print("❌ 所有域名均不可用")
    return None


DATA_DIR = os.path.expanduser(
    os.getenv("IKUUU_DATA_DIR", os.path.dirname(os.path.abspath(__file__)))
)
os.makedirs(DATA_DIR, exist_ok=True)
COOKIE_FILE = os.path.join(DATA_DIR, "ikuuu_cookies.json")
COOKIE_MAX_AGE_DAYS = 7


def load_cookie_store():
    if not os.path.exists(COOKIE_FILE):
        return {}
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_cookie_store(store):
    try:
        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"⚠️ 保存cookie失败: {e}")


def get_cookie_key(email, base_url):
    host = urlparse(base_url).netloc.lower()
    return f"{email}@@{host}"


def save_session_cookie(email, base_url, session):
    key = get_cookie_key(email, base_url)
    store = load_cookie_store()
    cookie_dict = requests.utils.dict_from_cookiejar(session.cookies)
    store[key] = {
        "email": email,
        "base_url": base_url,
        "saved_at": int(time.time()),
        "cookies": cookie_dict
    }
    save_cookie_store(store)


def load_session_cookie(email, base_url):
    key = get_cookie_key(email, base_url)
    store = load_cookie_store()
    item = store.get(key)
    if not item:
        return None

    saved_at = int(item.get("saved_at", 0))
    max_age = COOKIE_MAX_AGE_DAYS * 24 * 3600
    if not saved_at or time.time() - saved_at > max_age:
        return None

    cookies = item.get("cookies")
    if not isinstance(cookies, dict) or not cookies:
        return None
    return cookies


def clear_session_cookie(email, base_url):
    key = get_cookie_key(email, base_url)
    store = load_cookie_store()
    if key in store:
        del store[key]
        save_cookie_store(store)


def validate_cookie(session, base_url):
    try:
        resp = session.get(
            base_url + "/user",
            headers={"User-Agent": USER_AGENT},
            timeout=15,
            allow_redirects=True
        )

        final_url = resp.url.lower()
        text = resp.text or ""

        if resp.status_code != 200:
            return False

        if "/auth/login" in final_url:
            return False

        if "login" in final_url and "auth" in final_url:
            return False

        if "var originBody" in text or "剩余流量" in text or "/user/checkin" in text:
            return True

        return False
    except Exception:
        return False


def do_checkin_with_session(session, base_url):
    print("  [签到] 正在读取当前剩余流量", flush=True)
    flow_value, flow_unit = get_remaining_flow(session, base_url)

    checkin_data = None
    last_error = "签到响应解析失败"
    for attempt in range(1, 4):
        print(f"  [签到] 正在提交签到请求（第 {attempt}/3 次）", flush=True)
        checkin_res = session.post(
            base_url + '/user/checkin',
            headers={
                **HEADERS,
                'Origin': base_url,
                'Referer': base_url + '/user',
            },
            timeout=20,
            allow_redirects=True,
        )
        final_path = urlparse(checkin_res.url).path or '/'
        if checkin_res.status_code != 200:
            last_error = f"签到失败（状态码{checkin_res.status_code}）"
        elif final_path.startswith('/auth/login'):
            last_error = "签到请求被重定向到登录页"
        else:
            try:
                payload = checkin_res.json()
                if isinstance(payload, dict):
                    checkin_data = payload
                    break
                last_error = "签到响应 JSON 格式异常"
            except ValueError:
                content_type = checkin_res.headers.get('Content-Type', '').split(';')[0]
                last_error = f"签到响应不是 JSON（页面 {final_path}，类型 {content_type or '未知'}）"

        print(f"  [签到] {last_error}", flush=True)
        if attempt < 3:
            print("  [签到] 等待 2 秒后重试", flush=True)
            time.sleep(2)

    if checkin_data is None:
        return False, last_error, flow_value, flow_unit

    if checkin_data.get('ret') == 1:
        print("  [签到] 签到请求成功", flush=True)
        return True, f"成功 | {checkin_data.get('msg', '')}", flow_value, flow_unit

    checkin_msg = str(checkin_data.get('msg', '未知错误'))
    if is_already_checked_in(checkin_msg):
        print("  [签到] 今日已签到", flush=True)
        return True, f"成功 | {checkin_msg}", flow_value, flow_unit

    return False, f"签到失败：{checkin_msg}", flow_value, flow_unit


def get_remaining_flow(session, base_url):
    """获取用户剩余流量信息"""
    user_url = base_url.rstrip('/') + '/user'
    try:
        # 获取用户页面
        user_page = session.get(
            user_url,
            headers={"User-Agent": USER_AGENT},
            timeout=20,
            allow_redirects=True,
        )
        if urlparse(user_page.url).path.startswith('/auth/login'):
            return "登录已失效", ""
        if user_page.status_code != 200:
            return "获取流量失败", "状态码: " + str(user_page.status_code)

        # 提取并解码Base64内容
        match = re.search(r'var originBody = "([^"]+)"', user_page.text)
        if not match:
            return "未找到Base64内容", ""

        base64_content = match.group(1)
        decoded_content = base64.b64decode(base64_content).decode('utf-8')

        # 使用BeautifulSoup解析解码后的HTML
        soup = BeautifulSoup(decoded_content, 'html.parser')

        # 查找包含剩余流量的卡片
        flow_cards = soup.find_all('div', class_='card card-statistic-2')
        for card in flow_cards:
            h4_tag = card.find('h4')
            if h4_tag and '剩余流量' in h4_tag.text:
                # 查找流量数值
                counter_span = card.find('span', class_='counter')
                if counter_span:
                    flow_value = counter_span.text.strip()

                    # 查找流量单位
                    unit_text = ""
                    next_sibling = counter_span.next_sibling
                    if next_sibling:
                        unit_text = next_sibling.strip()

                    return flow_value, unit_text

        return "未找到", "流量信息"

    except Exception as e:
        return "流量获取异常", str(e)


def format_day_count(value):
    value = str(value)
    return f"{value}天" if value.isdecimal() else value


def get_user_info(session, base_url):
    flow = "未知"
    reset_days = "未知"
    expire_date = "未知"
    balance = "未知"

    try:
        print("  [账户] 正在读取账户信息", flush=True)
        user_page = session.get(
            base_url.rstrip('/') + "/user",
            headers={"User-Agent": USER_AGENT},
            timeout=20,
            allow_redirects=True,
        )

        if user_page.status_code == 200:

            match = re.search(
                r'var originBody = "([^"]+)"',
                user_page.text
            )

            if match:

                html = base64.b64decode(
                    match.group(1)
                ).decode(
                    "utf-8",
                    errors="ignore"
                )

                soup = BeautifulSoup(
                    html,
                    "html.parser"
                )

                cards = soup.find_all(
                    "div",
                    class_="card card-statistic-2"
                )

                for card in cards:

                    h4 = card.find("h4")

                    if not h4:
                        continue

                    title = h4.get_text(strip=True)

                    if title == "剩余流量":

                        counter = card.find(
                            "span",
                            class_="counter"
                        )

                        if counter:
                            value = counter.get_text(strip=True)

                            unit = str(
                                counter.next_sibling
                            ).strip()

                            flow = f"{value} {unit}"

                    elif title == "会员时长":

                        li = card.find(
                            "li",
                            class_="breadcrumb-item"
                        )

                        if li:

                            m = re.search(
                                r'(\d{4}-\d{2}-\d{2})',
                                li.get_text(
                                    " ",
                                    strip=True
                                )
                            )

                            if m:
                                expire_date = m.group(1)

                    elif title == "钱包余额":

                        counter = card.find(
                            "span",
                            class_="counter"
                        )

                        if counter:
                            balance = (
                                    "¥" +
                                    counter.get_text(strip=True)
                            )

        code_page = session.get(
            base_url.rstrip('/') + "/user/code",
            headers={"User-Agent": USER_AGENT},
            timeout=20,
            allow_redirects=True,
        )

        if code_page.status_code == 200:

            match = re.search(
                r'var originBody = "([^"]+)"',
                code_page.text
            )

            if match:

                html = base64.b64decode(
                    match.group(1)
                ).decode(
                    "utf-8",
                    errors="ignore"
                )

                # print("====== DECODE CODE PAGE ======")
                # print(html[:5000])
                # print("==============================")

                m = re.search(
                    r'(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})',
                    html
                )

                if m:

                    purchase_time = datetime.datetime.strptime(
                        m.group(1),
                        "%Y-%m-%d %H:%M:%S"
                    )

                    now = datetime.datetime.now()

                    next_reset = purchase_time

                    while next_reset <= now:
                        next_reset += datetime.timedelta(days=30)

                    reset_days = (
                            next_reset.date()
                            - now.date()
                    ).days

                    print(f"  购买时间:{purchase_time}")
                    print(f"  下次重置:{next_reset}")
                    print(f"  剩余总天数:{reset_days}")
        expire_info = expire_date
        if expire_date != "未知":
            try:
                expire_dt = datetime.date.fromisoformat(expire_date)
                expire_days = (expire_dt - datetime.date.today()).days
                expire_info = f"{expire_date}(总剩余{expire_days}天)"
            except ValueError:
                pass

        return (
            flow,
            str(reset_days),
            expire_info,
            balance
        )

    except Exception as e:

        print(f"获取用户信息失败: {e}")

        return (
            flow,
            reset_days,
            expire_date,
            balance
        )


def ikuuu_signin(email, password, mailbox_password=""):
    base_url = f'https://{ikun_host}'
    login_opts = get_login_opts()

    try:
        session = requests.session()
        print("  [账户] 正在检查本地登录会话", flush=True)

        # 1. 优先尝试本地cookie
        cached_cookies = load_session_cookie(email, base_url)

        if cached_cookies:
            session.cookies = requests.utils.cookiejar_from_dict(
                cached_cookies
            )

            if validate_cookie(session, base_url):

                print(
                    "  🍪 检测到有效cookie",
                    flush=True,
                )

                success, msg, flow_value, flow_unit = \
                    do_checkin_with_session(
                        session,
                        base_url
                    )

                flow, reset_days, expire_date, balance = \
                    get_user_info(
                        session,
                        base_url,
                    )

                if success:
                    return (
                        success,
                        msg + " | 使用cookie，未消耗token",
                        flow,
                        reset_days,
                        expire_date,
                        balance
                    )

                print(
                    "  ⚠️ cookie签到失败，改用帐密登录",
                    flush=True,
                )
                clear_session_cookie(
                    email,
                    base_url
                )
            else:
                print(
                    "  ⚠️ 本地cookie已失效，将改用帐密登录",
                    flush=True,
                )

                clear_session_cookie(
                    email,
                    base_url
                )

        # Record the mailbox before requesting a new code, so an old code cannot be reused.
        email_uid_checkpoint = None
        if mailbox_password:
            email_uid_checkpoint, email_lookup_error = prepare_login_email_code_lookup(
                email,
                mailbox_password,
            )
            if email_lookup_error:
                return (
                    False,
                    f"登录失败：{email_lookup_error}",
                    '无法获取',
                    '无法获取',
                    '无法获取',
                    '无法获取'
                )

        # 2. 帐密登录
        body, post_base_url, build_err = \
            build_login_body(
                base_url,
                email,
                password,
                login_opts,
                session
            )

        if build_err:
            return (
                False,
                f"登录失败：{build_err}",
                '无法获取',
                '无法获取',
                '无法获取',
                '无法获取'
            )

        email_code_requested_at = time.time()
        login_data, login_error = submit_login_request(
            session,
            post_base_url,
            body,
        )
        if login_error:
            return (
                False,
                f"登录失败：{login_error}",
                '无法获取',
                '无法获取',
                '无法获取',
                '无法获取'
            )

        if login_data.get('phase') == 'email_code' and mailbox_password:
            email_code, email_code_error = wait_for_login_email_code(
                email,
                mailbox_password,
                email_code_requested_at,
                email_uid_checkpoint,
            )
            if email_code_error:
                return (
                    False,
                    f"登录失败：{email_code_error}",
                    '无法获取',
                    '无法获取',
                    '无法获取',
                    '无法获取'
                )

            host = urlparse(post_base_url).netloc
            login_data, login_error = submit_login_request(
                session,
                post_base_url,
                {
                    'host': host,
                    'phase': 'email_code',
                    'email_code': email_code,
                },
            )
            if login_error:
                return (
                    False,
                    f"登录失败：{login_error}",
                    '无法获取',
                    '无法获取',
                    '无法获取',
                    '无法获取'
                )

        if not login_response_authenticated(login_data):
            print(f"  [登录] 登录未完成，当前阶段: {login_data.get('phase', 'unknown')}", flush=True)

            phase = login_data.get('phase')
            if phase == 'totp':
                login_message = '需要二步验证码，请配置 IKUUU_2FA_CODE'
            elif phase == 'email_code':
                if mailbox_password:
                    login_message = login_data.get('msg', '邮箱验证码校验失败')
                else:
                    login_message = '站点要求邮箱验证码，账号配置中未提供邮箱密码或授权码'
            else:
                login_message = login_data.get('msg', '未知错误')

            return (
                False,
                f"登录失败：{login_message}",
                '无法获取',
                '无法获取',
                '无法获取',
                '无法获取'
            )

        # 3. 登录成功
        save_session_cookie(
            email,
            base_url,
            session
        )

        print(
            "  💾 帐密登录成功，已保存cookie",
            flush=True,
        )

        # 4. 签到
        success, msg, flow_value, flow_unit = \
            do_checkin_with_session(
                session,
                post_base_url
            )

        flow, reset_days, expire_date, balance = \
            get_user_info(
                session,
                post_base_url,
            )

        if success:
            msg += " | 使用帐密登录"

        return (
            success,
            msg,
            flow,
            reset_days,
            expire_date,
            balance
        )

    except requests.exceptions.Timeout:

        return (
            False,
            '请求超时',
            '未知',
            '未知',
            '未知',
            '未知'
        )

    except Exception as e:

        return (
            False,
            f"请求异常：{str(e)}",
            '未知',
            '未知',
            '未知',
            '未知'
        )


def send_qinglong_notification(results, current_domain):
    """
    使用青龙面板内置通知系统发送通知
    需要青龙面板已配置通知渠道（如钉钉、企业微信等）
    """
    title = "iKuuu签到通知"

    # 构建消息内容
    success_count = sum(1 for res in results if res['success'])
    failure_count = len(results) - success_count

    message = [
        f"🔔 签到完成 | 成功：{success_count} 失败：{failure_count}",
        f"🌐 当前域名：{current_domain}",
        "================================"
    ]

    for index, res in enumerate(results, 1):
        status = "✅ 成功" if res['success'] else "❌ 失败"
        message.append(f"{index}. {res['email']}")
        message.append(f"   状态：{status}")
        message.append(f"   详情：{res['message']}")
        message.append(f"   剩余流量：{res['flow']}")
        message.append(f"   下次流量重置：{format_day_count(res['reset_days'])}")
        message.append(f"   会员到期：{res['expire_date']}")
        message.append(f"   钱包余额：{res['balance']}")
        message.append("--------------------------------")

    # 添加统计信息
    message.append("\n🕒 执行时间：" + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

    try:
        # 发送通知（青龙自动处理多通知渠道）
        send(title, "\n".join(message))
        print("✅ 通知已发送")
    except Exception as e:
        print(f"⚠️ 通知发送失败，请检查通知配置: {str(e)}")


def send_email_notification(results, current_domain, captcha_info=None):
    """
    使用已配置的 SMTP 服务发送邮件通知
    """
    title = os.getenv("IKUUU_MAIL_SUBJECT_PREFIX", "iKuuu 签到通知")

    success_count = sum(1 for res in results if res["success"])
    failure_count = len(results) - success_count

    message = [
        f"🔔 签到完成 | 成功：{success_count} 失败：{failure_count}",
        f"🌐 当前域名：{current_domain}",
    ]

    # ✅ 在这里加（关键位置）
    if captcha_info:
        message.append(f"🔐 {captcha_info}")

    message.append("=" * 50)

    for index, res in enumerate(results, 1):
        status = "✅ 成功" if res["success"] else "❌ 失败"
        message.append(f"{index}. {res['email']}")
        message.append(f"   状态：{status}")
        message.append(f"   详情：{res['message']}")
        message.append(f"   剩余流量：{res['flow']}")
        message.append(f"   下次流量重置：{format_day_count(res['reset_days'])}")
        message.append(f"   会员到期：{res['expire_date']}")
        message.append(f"   钱包余额：{res['balance']}")
        message.append("-" * 50)

    message.append(
        "🕒 执行时间：" +
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )

    try:
        send_smtp_mail(title, "\n".join(message))
        print("✅ 邮件通知已发送")
    except Exception as e:
        print(f"⚠️ 邮件发送失败: {e}")


def send_mail_163(subject, content):
    send_smtp_mail(subject, content)


def send_outlookmail_notification(results, current_domain):
    """
    使用 Outlook SMTP 发送邮件通知
    适用于 GitHub Actions
    """
    title = "iKuuu 签到通知"

    success_count = sum(1 for res in results if res['success'])
    failure_count = len(results) - success_count

    message = [
        f"🔔 签到完成 | 成功：{success_count} 失败：{failure_count}",
        f"🌐 当前域名：{current_domain}",
        "================================"
    ]

    for index, res in enumerate(results, 1):
        status = "✅ 成功" if res['success'] else "❌ 失败"
        message.append(f"{index}. {res['email']}")
        message.append(f"   状态：{status}")
        message.append(f"   详情：{res['message']}")
        message.append(f"   剩余流量：{res['flow']}")
        message.append(f"   下次流量重置：{format_day_count(res['reset_days'])}")
        message.append(f"   会员到期：{res['expire_date']}")
        message.append(f"   钱包余额：{res['balance']}")
        message.append("--------------------------------")

    message.append(
        "\n🕒 执行时间：" +
        datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    )

    try:
        send_outlook_mail(title, "\n".join(message))
        print("✅ 邮件通知已发送")
    except Exception as e:
        print(f"⚠️ 邮件发送失败: {str(e)}")


def send_outlook_mail(subject, content):
    print("MAIL_USER exists:", bool(os.getenv("MAIL_USER")))
    print("MAIL_PASS exists:", bool(os.getenv("MAIL_PASS")))
    print("MAIL_TO exists:", bool(os.getenv("MAIL_TO")))

    MAIL_USER = os.getenv("MAIL_USER")
    MAIL_PASS = os.getenv("MAIL_PASS")
    MAIL_TO = os.getenv("MAIL_TO")

    if not MAIL_USER or not MAIL_PASS or not MAIL_TO:
        raise RuntimeError("MAIL_USER / MAIL_PASS / MAIL_TO 未完整配置")

    receivers = [x.strip() for x in MAIL_TO.split(",") if x.strip()]

    msg = MIMEText(content, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = MAIL_USER
    msg["To"] = ", ".join(receivers)

    server = smtplib.SMTP("smtp.office365.com", 587)
    server.starttls()
    server.login(MAIL_USER, MAIL_PASS)
    server.send_message(msg, from_addr=MAIL_USER, to_addrs=receivers)
    server.quit()


if __name__ == "__main__":
    if "--send-test" in sys.argv:
        send_smtp_mail(
            os.getenv("IKUUU_MAIL_SUBJECT_PREFIX", "iKuuu 签到通知") + "（测试）",
            "SMTP 配置测试成功。",
        )
        print("✅ 测试邮件已发送")
        raise SystemExit(0)

    print("🚀 iKuuu签到脚本启动")
    print("=" * 50)

    # ==================== 域名检查和更新 ====================
    # 首先检查是否有域名更新通知
    latest_host = None
    if os.getenv("IKUUU_DISABLE_SELF_UPDATE", "0") != "1":
        latest_host = get_latest_ikun_host()
    if latest_host and latest_host != ikun_host:
        print(f"🔄 检测到新域名: {latest_host}")
        if update_self_host(latest_host):
            ikun_host = latest_host

    # 寻找可用域名
    working_domain = find_working_domain()
    if not working_domain:
        print("💥 无法找到可用域名，脚本退出")
        exit(1)

    print(f"🎯 使用域名: {working_domain}")
    print("=" * 50)

    # ==================== 账户处理 ====================
    accounts = get_accounts()
    provider_info = get_captcha_provider_only()
    if provider_info:
        print(f"🔐 {provider_info}")

    if not accounts:
        print("❌ 未找到有效账户")
        exit(1)

    # ==================== 执行签到 ====================
    results = []
    for index, (email, pwd, mailbox_password) in enumerate(accounts, 1):
        print(f"\n👤 [{index}/{len(accounts)}] 处理账户: {email}")
        success, msg, flow, reset_days, expire_date, balance = ikuuu_signin(
            email,
            pwd,
            mailbox_password,
        )
        results.append({
            'email': email,
            'success': success,
            'message': msg,
            'flow': flow,
            'reset_days': reset_days,
            'expire_date': expire_date,
            'balance': balance
        })

        status_icon = "✅" if success else "❌"
        print(f"  {status_icon} 结果: {msg}")
        print(f"  📊 剩余流量: {flow}")
        print(f"  🔄 下次流量重置: {format_day_count(reset_days)}")
        print(f"  👑 会员到期: {expire_date}")
        print(f"  💰 钱包余额: {balance}")

        # 账户间延迟防止请求过快
        if index < len(accounts):  # 最后一个账户不需要延迟
            time.sleep(2)
    captcha_info = get_captcha_info()
    # ==================== 结果通知 ====================
    print("\n📢 正在发送通知...")
    # send_qinglong_notification(results, working_domain)
    # send_mail_notification(results, working_domain)
    send_email_notification(results, working_domain, captcha_info)
    # ==================== 本地结果输出 ====================
    print("\n📊 签到结果汇总:")
    print("=" * 50)
    success_count = sum(1 for res in results if res['success'])
    print(f"🎯 总账户数: {len(results)}")
    print(f"✅ 成功: {success_count}")
    print(f"❌ 失败: {len(results) - success_count}")
    print(f"🌐 使用域名: {working_domain}")
    if captcha_info:
        print(f"🔐 {captcha_info}")
    print("=" * 50)

    for res in results:
        status_icon = "✅" if res['success'] else "❌"
        print(f"{status_icon} {res['email']}")
        print(f"   详情: {res['message']}")
        print(f"   剩余流量: {res['flow']}")
        print(f"   下次流量重置: {format_day_count(res['reset_days'])}")
        print(f"   会员到期: {res['expire_date']}")
        print(f"   钱包余额: {res['balance']}")

    print("=" * 50)
    print("🏁 脚本执行完成")
