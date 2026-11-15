# Mailcandor for Python

Official Python SDK for the [Mailcandor](https://mailcandor.com) email API. Python 3.9+, standard library only.

```bash
pip install mailcandor
```

```python
import mailcandor

client = mailcandor.Client("mc_live_...")  # or set MAILCANDOR_API_KEY

email = client.emails.send({
    "from": "Acme <hello@acme.com>",
    "to": "sam@example.com",
    "subject": "Your login code",
    "html": "<p>Your code is <b>481 203</b></p>",
    "reply_to": "support@acme.com",
    "scheduled_at": "in 1 hour",  # optional, up to 30 days
})
```

Errors raise `mailcandor.MailcandorError` with `.type`, `.field` and `.status`.

Areas: `emails` (send, get, list, update, cancel, check), `batch.send`, `domains` (create, list, get, verify, health), `api_keys`, `receiving` (list, get, attachments, attachment), `webhooks` (create, list, get, update, remove, rotate_secret, messages, attempts, replay), `suppressions`, `reviews`, `whoami()`, `usage()`.

## Verifying webhooks

```python
event = mailcandor.verify_webhook(request.get_data(as_text=True), request.headers, os.environ["MAILCANDOR_WEBHOOK_SECRET"])
```

## Development

```bash
python3 -m unittest discover -s tests
```
