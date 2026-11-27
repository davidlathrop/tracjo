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

`SMTPThreadedServer` is a real SMTP server, for the tests of
`SmtpEmailSender` itself (Trac's ``trac.tests._smtpd``, without
``asyncore`` and ``smtpd``, which Python no longer has): it accepts the
``PLAIN``, ``LOGIN`` and ``CRAM-MD5`` authentication methods.
"""

import base64
import hmac
import os
import socketserver
import threading
from email.header import decode_header as _email_decode_header

from django.core import mail

__all__ = ["Outbox", "SMTPThreadedServer", "decode_header", "parse_smtp_message"]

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


def _b64decode(value):
    return str(base64.b64decode(value, validate=True), "utf-8")


def _b64encode(value):
    if isinstance(value, str):
        value = value.encode("utf-8")
    return str(base64.b64encode(value), "ascii")


class _SMTPHandler(socketserver.StreamRequestHandler):
    """One SMTP session: the commands an SMTP client such as `smtplib`
    sends, with the authentication method of the server."""

    def reply(self, *lines):
        for line in lines[:-1]:
            self.wfile.write(f"{line[:3]}-{line[4:]}\r\n".encode())
        self.wfile.write(f"{lines[-1]}\r\n".encode())

    def readline(self):
        line = self.rfile.readline()
        if not line:
            raise EOFError
        return str(line, "utf-8").removesuffix("\n").removesuffix("\r")

    def handle(self):
        server = self.server.owner
        self.reply("220 localhost SMTP test server")
        authenticated = server.authmethod is None
        mailfrom, rcpttos = None, []
        try:
            while True:
                verb, _, arg = self.readline().partition(" ")
                verb = verb.upper()
                if verb == "EHLO":
                    auth = server.authmethod
                    features = [f"250 AUTH {auth}"] if auth else []
                    self.reply("250 localhost", *features, "250 HELP")
                elif verb == "HELO":
                    self.reply("250 localhost")
                elif verb == "AUTH":
                    if self.authenticate(server, arg):
                        authenticated = True
                        self.reply("235 Authentication successful")
                    else:
                        self.reply("535 Authentication failed")
                        return
                elif verb == "MAIL":
                    if not authenticated:
                        self.reply("530 Authentication required")
                        return
                    mailfrom = arg.partition(":")[2].split()[0].strip("<>")
                    self.reply("250 OK")
                elif verb == "RCPT":
                    rcpttos.append(arg.partition(":")[2].split()[0].strip("<>"))
                    self.reply("250 OK")
                elif verb == "DATA":
                    self.reply("354 End data with <CR><LF>.<CR><LF>")
                    lines = []
                    while (line := self.readline()) != ".":
                        lines.append(line[1:] if line.startswith(".") else line)
                    server.message = {
                        "mailfrom": mailfrom,
                        "rcpttos": rcpttos,
                        "data": "\r\n".join(lines),
                    }
                    self.reply("250 OK")
                elif verb in ("RSET", "NOOP"):
                    if verb == "RSET":
                        mailfrom, rcpttos = None, []
                    self.reply("250 OK")
                elif verb == "QUIT":
                    self.reply("221 Bye")
                    return
                else:
                    self.reply("502 Command not implemented")
        except EOFError:
            pass

    def authenticate(self, server, arg):
        method, _, response = arg.partition(" ")
        if method.upper() != server.authmethod:
            return False
        try:
            if method.upper() == "PLAIN":
                if not response:
                    self.reply("334 ")
                    response = self.readline()
                creds = _b64decode(response).split("\0")
                if len(creds) != 3 or (creds[0] and creds[0] != creds[1]):
                    return False
                user, password = creds[1:]
            elif method.upper() == "LOGIN":
                if response:
                    user = _b64decode(response)
                else:
                    self.reply("334 " + _b64encode("Username"))
                    user = _b64decode(self.readline())
                self.reply("334 " + _b64encode("Password"))
                password = _b64decode(self.readline())
            else:  # CRAM-MD5
                challenge = os.urandom(64)
                self.reply("334 " + _b64encode(challenge))
                user, digest = _b64decode(self.readline()).split(" ", 1)
                expected = hmac.HMAC(
                    server.password.encode("utf-8"), challenge, "md5"
                ).hexdigest()
                return user == server.user and hmac.compare_digest(digest, expected)
        except ValueError, UnicodeDecodeError:
            return False
        return user == server.user and password == server.password


class _TCPServer(socketserver.TCPServer):
    allow_reuse_address = True


class SMTPThreadedServer:
    """An SMTP server running in a thread of its own, keeping the last
    message it received (Trac's test server).

    :param port: the port to listen to on ``127.0.0.1``; 0, the default,
        picks a free one, which `port` gives once the server is started
    :param authmethod: ``None``, ``'PLAIN'``, ``'LOGIN'`` or
        ``'CRAM-MD5'``: the authentication the server requires
    """

    host = "127.0.0.1"

    def __init__(self, port=0, authmethod=None, user=None, password=None):
        self.port = port
        self.authmethod = authmethod
        self.user = user
        self.password = password
        self.message = None
        self.server = None
        self.thread = None

    def start(self):
        self.server = _TCPServer((self.host, self.port), _SMTPHandler)
        self.server.owner = self
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}
        )
        self.thread.daemon = True
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def get_sender(self):
        return self.message and self.message["mailfrom"]

    def get_recipients(self):
        return self.message["rcpttos"] if self.message else []

    def get_message(self):
        return self.message and self.message["data"]

    def cleanup(self):
        self.message = None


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
