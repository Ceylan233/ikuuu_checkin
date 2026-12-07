import base64
import datetime
import importlib.util
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "auto_check_in_ikuuu.py"


def load_monitor():
    spec = importlib.util.spec_from_file_location("ikuuu_checkin_retry", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Response:
    def __init__(self, url, payload=None, text="", content_type="text/html"):
        self.url = url
        self.status_code = 200
        self._payload = payload
        self.text = text
        self.headers = {"Content-Type": content_type}

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class CheckinTests(unittest.TestCase):
    def test_capsolver_failure_records_task_id_and_error_code(self):
        monitor = load_monitor()
        created = mock.Mock()
        created.json.return_value = {"taskId": "test-task"}
        failed = mock.Mock()
        failed.json.return_value = {
            "errorId": 1,
            "errorCode": "ERROR_CAPTCHA_UNSOLVABLE",
            "errorDescription": "Failed to solve the captcha: 1505",
        }

        with ExitStack() as stack:
            stack.enter_context(
                mock.patch.object(monitor, "get_captcha_api_key", return_value="test-key")
            )
            stack.enter_context(
                mock.patch.object(monitor.requests, "post", side_effect=[created, failed])
            )
            stack.enter_context(mock.patch.object(monitor.time, "sleep"))
            log = stack.enter_context(mock.patch("builtins.print"))
            solution, error = monitor.solve_geetest_v4(
                "https://ikuuu.example", "test-captcha", {}, {}
            )

        self.assertIsNone(solution)
        self.assertIn("ERROR_CAPTCHA_UNSOLVABLE", error)
        self.assertIn("1505", error)
        logged = [call.args[0] for call in log.call_args_list]
        self.assertTrue(any("taskId=test-task" in line for line in logged))
        self.assertFalse(any("尝试下一个" in line for line in logged))
        self.assertFalse(any("test-key" in line for line in logged))

    def test_login_build_error_appears_only_in_notification_details(self):
        monitor = load_monitor()
        error = "验证码解码失败: CapSolver getTaskResult失败: Failed to solve the captcha: 1505"
        email = "user@example.com"
        with mock.patch.object(monitor, "load_session_cookie", return_value=None):
            with mock.patch.object(monitor, "build_login_body", return_value=(None, None, error)):
                success, message, flow, reset_days, expire_date, balance = monitor.ikuuu_signin(
                    email, "example-password"
                )

        self.assertFalse(success)
        results = [{
            "email": email,
            "success": success,
            "message": message,
            "flow": flow,
            "reset_days": reset_days,
            "expire_date": expire_date,
            "balance": balance,
        }]
        with mock.patch.object(monitor, "send_smtp_mail") as send:
            monitor.send_email_notification(results, "ikuuu.example")

        _, content = send.call_args.args
        self.assertEqual(content.count(error), 1)
        self.assertIn(f"详情：登录失败：{error}", content)
        self.assertIn("下次流量重置：无法获取\n", content)
        self.assertEqual(monitor.format_day_count("20"), "20天")
        self.assertEqual(monitor.format_day_count(0), "0天")
        self.assertEqual(monitor.format_day_count("未知"), "未知")

    def test_unknown_membership_expiry_omits_unknown_day_count(self):
        monitor = load_monitor()
        session = mock.Mock()
        session.get.return_value = Response("https://ikuuu.example/user")

        _, _, expire_date, _ = monitor.get_user_info(session, "https://ikuuu.example")

        self.assertEqual(expire_date, "未知")

    def test_known_membership_expiry_is_displayed_without_reset_data(self):
        monitor = load_monitor()
        expiry = datetime.date.today() + datetime.timedelta(days=20)
        html = (
            '<div class="card card-statistic-2"><h4>会员时长</h4>'
            f'<li class="breadcrumb-item">{expiry}</li></div>'
        )
        wrapped = 'var originBody = "' + base64.b64encode(html.encode()).decode() + '"'
        session = mock.Mock()
        session.get.side_effect = [
            Response("https://ikuuu.example/user", text=wrapped),
            Response("https://ikuuu.example/user/code"),
        ]

        _, reset_days, expire_date, _ = monitor.get_user_info(session, "https://ikuuu.example")

        self.assertEqual(reset_days, "未知")
        self.assertEqual(expire_date, f"{expiry}(总剩余20天)")

    def test_checkin_retries_after_login_page_then_succeeds(self):
        monitor = load_monitor()
        session = mock.Mock()
        session.post.side_effect = [
            Response("https://ikuuu.example/auth/login", text="<html></html>"),
            Response(
                "https://ikuuu.example/user/checkin",
                payload={"ret": 1, "msg": "签到成功"},
            ),
        ]

        with mock.patch.object(
            monitor, "get_remaining_flow", return_value=("10", "GB")
        ) as get_remaining_flow, mock.patch.object(monitor.time, "sleep") as sleep:
            success, message, flow, unit = monitor.do_checkin_with_session(
                session, "https://ikuuu.example"
            )

        self.assertTrue(success)
        self.assertIn("签到成功", message)
        self.assertEqual((flow, unit), ("10", "GB"))
        self.assertEqual(session.post.call_count, 2)
        get_remaining_flow.assert_called_once_with(session, "https://ikuuu.example")
        sleep.assert_called_once_with(2)
        headers = session.post.call_args.kwargs["headers"]
        self.assertEqual(headers["Origin"], "https://ikuuu.example")
        self.assertEqual(headers["Referer"], "https://ikuuu.example/user")

    def test_remaining_flow_uses_authenticated_session_and_actual_domain(self):
        monitor = load_monitor()
        html = (
            '<div class="card card-statistic-2"><h4>剩余流量</h4>'
            '<span class="counter">12.34</span> GB</div>'
        )
        wrapped = 'var originBody = "' + base64.b64encode(html.encode()).decode() + '"'
        response = Response("https://ikuuu.example/user", text=wrapped)
        session = mock.Mock()
        session.get.return_value = response

        flow, unit = monitor.get_remaining_flow(session, "https://ikuuu.example")

        self.assertEqual((flow, unit), ("12.34", "GB"))
        session.get.assert_called_once_with(
            "https://ikuuu.example/user",
            headers={"User-Agent": monitor.USER_AGENT},
            timeout=20,
            allow_redirects=True,
        )


if __name__ == "__main__":
    unittest.main()
