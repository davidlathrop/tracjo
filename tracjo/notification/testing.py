"""Helpers for tests that check the notifications sent (ported from
``trac.tests.notification``).

Trac's tests run an SMTP server and look at what it receives. Tracjo's
tests send through Django's local memory mailer, which the test settings
make the default mailer: `Outbox` reads the last message from
``django.core.mail.outbox`` with the methods of Trac's test server, and
`parse_smtp_message` splits it as Trac's tests do::

    smtpd = Outbox()
    NotificationSystem().notify(event)
    headers, body = parse_smtp_message(smtpd.get_message())
    assert smtpd.get_recipients() == ["joe@example.org"]
"""

from email.header import decode_header as _email_decode_header

from django.core import mail

__all__ = ["Outbox", "decode_header", "parse_smtp_message"]

CR = "\r"


class Outbox:
    """The last message sent through the default mailer, as Trac's test
    SMTP server shows it: `get_sender` and `get_recipients` give the
    envelope, `get_message` the message as received (a string, without
    the final end of line)."""

    @staticmethod
    def _messages():
        return getattr(mail, "outbox", [])

    def _last(self):
        messages = self._messages()
        return messages[-1] if messages else None

    def get_sender(self):
        message = self._last()
        return message.from_email if message is not None else None

    def get_recipients(self):
        message = self._last()
        return list(message.recipients()) if message is not None else []

    def get_message(self):
        message = self._last()
        if message is None:
            return None
        content = message.composed
        if content.endswith(b"\r\n"):
            content = content[:-2]
        return str(content, "utf-8")

    def get_messages(self):
        """Return all the messages sent since the last `cleanup`, as
        `get_message` returns the last one."""
        messages = []
        for message in self._messages():
            content = message.composed
            if content.endswith(b"\r\n"):
                content = content[:-2]
            messages.append(str(content, "utf-8"))
        return messages

    def cleanup(self):
        """Forget the messages sent."""
        if hasattr(mail, "outbox"):
            mail.outbox.clear()


def decode_header(header):
    """Decode a MIME-encoded header value"""
    parts = []
    for s, charset in _email_decode_header(header):
        if charset:
            s = str(s, charset)
        elif isinstance(s, bytes):
            s = str(s, "utf-8")
        parts.append(s)
    return "".join(parts)


def parse_smtp_message(msg, decode=True):
    """Split a SMTP message into its headers and body.
    Returns a (headers, body) tuple
    We do not use the email/MIME Python facilities here
    as they may accept invalid RFC822 data, or data we do not
    want to support nor generate"""
    if msg is None:
        raise AssertionError("msg is None")
    headers = {}
    lh = None
    lval = None
    body = None
    # last line does not contain the final line ending
    msg += "\r\n"
    for line in msg.splitlines(True):
        if body is not None:
            # append current line to the body
            if line[-2] == CR:
                body += line[0:-2]
                body += "\n"
            else:
                raise AssertionError(f"body misses CRLF: {line} (0x{ord(line[-1]):x})")
        else:
            if line[-2] != CR:
                # RFC822 requires CRLF at end of field line
                raise AssertionError(
                    f"header field misses CRLF: {line} (0x{ord(line[-1]):x})"
                )
            # discards CR
            line = line[0:-2]
            if line.strip() == "":
                # end of headers, body starts
                body = ""
            else:
                val = None
                if line[0] in " \t":
                    # continuation of the previous line
                    if not lh:
                        # unexpected multiline
                        raise AssertionError(f"unexpected folded line: {line}")
                    val = line.strip(" \t")
                    if lval:
                        val = " " + val
                    # appends the current line to the previous one
                    if not isinstance(headers[lh], tuple):
                        headers[lh] += val
                    else:
                        headers[lh][-1] += val
                else:
                    # splits header name from value
                    (h, v) = line.split(":", 1)
                    val = v.strip()
                    if h in headers:
                        if isinstance(headers[h], tuple):
                            headers[h] += val
                        else:
                            headers[h] = (headers[h], val)
                    else:
                        headers[h] = val
                    # stores the last header (for multi-line headers)
                    lh = h
                lval = val
    # decode headers
    if decode:
        for h in headers:
            v = headers[h]
            if isinstance(v, tuple):
                v = tuple(map(decode_header, v))
            else:
                v = decode_header(v)
            headers[h] = v
    # returns the headers and the message body
    return headers, body
