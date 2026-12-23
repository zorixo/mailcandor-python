import base64, hashlib, hmac, json, os, sys, time, unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import mailcandor  # noqa: E402


class Fake:
    def __init__(self, status=200, body=b"{}"):
        self.status, self.body, self.calls = status, body, []

    def __call__(self, method, url, headers, data, timeout):
        self.calls.append((method, url, headers, json.loads(data) if data else None))
        return self.status, self.body


class ClientTest(unittest.TestCase):
    def test_send_body_aliases_and_idempotency(self):
        t = Fake(202, b'{"id":"e1","status":"scheduled"}')
        c = mailcandor.Client("mc_live_t", transport=t)
        out = c.emails.send({"from_": "a@x.test", "to": "b@y.test", "subject": "Hi", "text": "Hi", "replyTo": "r@y.test",
                             "scheduledAt": datetime(2030, 1, 1, 9, tzinfo=timezone.utc),
                             "attachments": [{"filename": "a.txt", "content": b"hey"}]}, idempotency_key="k1")
        method, url, headers, body = t.calls[0]
        self.assertEqual(out["id"], "e1")
        self.assertEqual(url, "https://api.mailcandor.com/v1/emails")
        self.assertEqual(headers["Idempotency-Key"], "k1")
        self.assertEqual(body["from"], "a@x.test")
        self.assertEqual(body["reply_to"], "r@y.test")
        self.assertEqual(body["scheduled_at"], "2030-01-01T09:00:00+00:00")
        self.assertEqual(body["attachments"][0]["content"], base64.b64encode(b"hey").decode())

    def test_error_raises_with_type_field_status(self):
        c = mailcandor.Client("k", transport=Fake(422, b'{"error":{"type":"validation_error","message":"Add subject.","field":"subject"}}'))
        with self.assertRaises(mailcandor.MailcandorError) as ctx:
            c.emails.send({"from": "a@x.test", "to": "b@y.test", "text": "t"})
        self.assertEqual((ctx.exception.type, ctx.exception.field, ctx.exception.status), ("validation_error", "subject", 422))

    def test_paths_and_query(self):
        t = Fake()
        c = mailcandor.Client("k", base_url="https://example.test/v1/", transport=t)
        c.emails.list(limit=5, status="bounced")
        c.receiving.attachment("e 1", "a1")
        c.webhooks.replay("w1", "m1")
        c.emails.cancel("e9")
        self.assertEqual(t.calls[0][1], "https://example.test/v1/emails?limit=5&status=bounced")
        self.assertEqual(t.calls[1][1], "https://example.test/v1/emails/receiving/e%201/attachments/a1")
        self.assertEqual(t.calls[2][0], "POST")
        self.assertEqual(t.calls[3][1], "https://example.test/v1/emails/e9/cancel")

    def test_contacts_and_broadcasts(self):
        t = Fake()
        c = mailcandor.Client("k", transport=t)
        c.contacts.update("a1", "jo+x@b.test", {"first_name": "Jo"})
        c.broadcasts.send("b1")
        c.broadcasts.send("b1", scheduled_at=datetime(2030, 1, 1, tzinfo=timezone.utc))
        self.assertEqual(t.calls[0][:2], ("PATCH", "https://api.mailcandor.com/v1/audiences/a1/contacts/jo%2Bx%40b.test"))
        self.assertEqual(t.calls[1][3], {})
        self.assertEqual(t.calls[2][3], {"scheduled_at": "2030-01-01T00:00:00+00:00"})

    def test_html_error_page_is_a_mailcandor_error(self):
        c = mailcandor.Client("k", transport=Fake(502, b"<html>Bad gateway</html>"))
        with self.assertRaises(mailcandor.MailcandorError) as ctx:
            c.whoami()
        self.assertEqual(ctx.exception.status, 502)

    def test_verify_webhook(self):
        raw = b"k" * 32
        secret = "mcws_" + base64.b64encode(raw).decode()
        payload = '{"type":"email.received","data":{"email_id":"e1"}}'
        ts = str(int(time.time()))
        sig = base64.b64encode(hmac.new(raw, f"m1.{ts}.{payload}".encode(), hashlib.sha256).digest()).decode()
        ev = mailcandor.verify_webhook(payload, {"Webhook-Id": "m1", "Webhook-Timestamp": ts, "Webhook-Signature": f"v1,{sig}"}, secret)
        self.assertEqual(ev["type"], "email.received")
        with self.assertRaises(mailcandor.MailcandorError):
            mailcandor.verify_webhook(payload + " ", {"svix-id": "m1", "svix-timestamp": ts, "svix-signature": f"v1,{sig}"}, secret)
        with self.assertRaises(mailcandor.MailcandorError):
            mailcandor.verify_webhook(payload, {"webhook-id": "m1", "webhook-timestamp": str(int(ts) - 3600), "webhook-signature": f"v1,{sig}"}, secret)

    def test_missing_key(self):
        os.environ.pop("MAILCANDOR_API_KEY", None)
        with self.assertRaises(ValueError):
            mailcandor.Client()


if __name__ == "__main__":
    unittest.main()
