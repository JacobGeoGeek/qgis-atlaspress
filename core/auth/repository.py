import json

from qgis.core import QgsNetworkAccessManager
from qgis.PyQt.QtCore import QByteArray, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest


class AuthRepository:
    def __init__(self, base_url, publishable_key, network=None):
        self._base_url = QUrl(base_url)
        self._key = publishable_key
        self._network = network

    def _post(self, endpoint, payload, callback, token=None):
        request = QNetworkRequest(self._base_url.resolved(QUrl(f"/auth/v1/{endpoint}")))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"apikey", self._key.encode())
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
        )
        request.setTransferTimeout(15000)

        if token:
            request.setRawHeader(b"Authorization", f"Bearer {token}".encode())

        network = self._network or QgsNetworkAccessManager.instance()
        reply = network.post(request, QByteArray(json.dumps(payload).encode()))

        def finished():
            status = int(reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0)
            data = None
            # Qt retains the HTTP status if the connection fails after the headers arrive.
            if 200 <= status < 300 and reply.error() != QNetworkReply.NetworkError.NoError:
                status = 0
            else:
                try:
                    data = json.loads(bytes(reply.readAll()))
                except ValueError:
                    pass
            reply.deleteLater()
            callback(status, data if isinstance(data, dict) else {})

        reply.finished.connect(finished)
        return reply

    def request_code(self, email, callback):
        return self._post("otp", {"email": email, "create_user": False}, callback)

    def verify_code(self, email, code, callback):
        return self._post("verify", {"email": email, "token": code, "type": "email"}, callback)

    def refresh(self, token, callback):
        return self._post("token?grant_type=refresh_token", {"refresh_token": token}, callback)

    def sign_out(self, token, callback):
        return self._post("logout?scope=local", {}, callback, token=token)
