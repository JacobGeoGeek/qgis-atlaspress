import json

from qgis.core import (
    QgsBlockingNetworkRequest,
    QgsFeedback,
    QgsNetworkAccessManager,
    QgsNetworkReplyContent,
)
from qgis.PyQt.QtCore import QByteArray, QEventLoop, Qt, QUrl
from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

from ..auth.access import SessionAccess
from .model.http_response import HttpResponse


class HttpClient:
    def __init__(self, base_url: str, access: SessionAccess | None = None) -> None:
        self._base_url = QUrl(base_url)
        self._access = access

    @property
    def signed_in(self) -> bool:
        return self._access is not None and self._access.active

    def _build_url(self, endpoint: str) -> QUrl:
        return self._base_url.resolved(QUrl(endpoint))

    def _prepare(
        self,
        endpoint: str,
        use_auth: bool = True,
        content_type: str = "application/json",
        *,
        feedback: QgsFeedback | None = None,
    ) -> tuple[QNetworkRequest | HttpResponse, str | None]:
        if feedback is not None and feedback.isCanceled():
            return self._cancelled_response(), None
        url = self._build_url(endpoint)
        request = QNetworkRequest(url)
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, content_type)
        access = self._access
        if access is None or not access.active:
            return self._session_error(401), None
        if not use_auth:
            return request, None
        if (url.scheme(), url.authority()) != (self._base_url.scheme(), self._base_url.authority()):
            return self._session_error(0), None
        token, status = access.credentials(feedback.isCanceled if feedback is not None else None)
        if feedback is not None and feedback.isCanceled():
            return self._cancelled_response(), None
        if not token:
            return self._session_error(status), token
        request.setRawHeader(b"Authorization", f"Bearer {token}".encode())
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy,
        )
        return request, token

    @staticmethod
    def _session_error(status: int) -> HttpResponse:
        return HttpResponse(
            QgsBlockingNetworkRequest.NetworkError,
            (
                "Sign in to AtlasPress again."
                if status == 401
                else "Could not refresh your AtlasPress session. Try again."
            ),
            None,
            status_override=status,
        )

    def _check_response(self, response: HttpResponse, token: str | None) -> HttpResponse:
        if self._access is not None and token and response.status_code() == 401:
            self._access.rejected(token)
        return response

    def _build_response(
        self,
        request: QgsBlockingNetworkRequest,
        error_code: QgsBlockingNetworkRequest.ErrorCode,
    ) -> HttpResponse:
        reply = request.reply()
        error_message = reply.errorString() if reply is not None else request.errorMessage()
        return HttpResponse(
            error_code=error_code,
            error_message=error_message,
            reply=reply,
        )

    def _build_reply_content(self, reply: QNetworkReply) -> QgsNetworkReplyContent:
        reply_content = QgsNetworkReplyContent(reply)
        reply_content.setContent(reply.readAll())
        return reply_content

    @property
    def base_url(self) -> str:
        return self._base_url.toString()

    def get(self, endpoint: str, feedback: QgsFeedback | None = None) -> HttpResponse:
        for attempt in range(2):
            request, token = self._prepare(endpoint, feedback=feedback)
            if feedback is not None and feedback.isCanceled():
                return self._cancelled_response()
            if isinstance(request, HttpResponse):
                return request

            reply = QgsBlockingNetworkRequest()
            error_code = (
                reply.get(request, True, feedback) if feedback is not None else reply.get(request)
            )
            response = self._build_response(reply, error_code)
            if (
                attempt
                or response.status_code() != 401
                or (feedback is not None and feedback.isCanceled())
            ):
                return response
            self._check_response(response, token)
        return response

    @staticmethod
    def _cancelled_response() -> HttpResponse:
        return HttpResponse(
            QgsBlockingNetworkRequest.NetworkError, "Request cancelled.", None, status_override=0
        )

    def post(
        self,
        endpoint: str,
        payload: dict[str, object] | None = None,
        *,
        feedback: QgsFeedback | None = None,
    ) -> HttpResponse:
        request, token = self._prepare(endpoint, feedback=feedback)
        if isinstance(request, HttpResponse):
            return request

        body = QByteArray(json.dumps(payload).encode()) if payload else QByteArray()
        if feedback is not None and feedback.isCanceled():
            return self._cancelled_response()
        reply = QgsBlockingNetworkRequest()
        error_code = (
            reply.post(request, body, feedback=feedback)
            if feedback is not None
            else reply.post(request, body)
        )
        return self._check_response(self._build_response(reply, error_code), token)

    def patch(
        self,
        endpoint: str,
        payload: dict[str, object] | None = None,
        *,
        feedback: QgsFeedback | None = None,
    ) -> HttpResponse:
        request, token = self._prepare(endpoint, feedback=feedback)
        if isinstance(request, HttpResponse):
            return request

        body = QByteArray(json.dumps(payload).encode()) if payload else QByteArray()

        manager = QgsNetworkAccessManager.instance()
        if feedback is not None and feedback.isCanceled():
            return self._cancelled_response()
        reply = manager.sendCustomRequest(request, b"PATCH", body)
        event_loop = QEventLoop()
        reply.finished.connect(event_loop.quit)
        if feedback is not None:
            feedback.canceled.connect(reply.abort, Qt.ConnectionType.QueuedConnection)
            if feedback.isCanceled() and not reply.isFinished():
                reply.abort()
        if not reply.isFinished():
            event_loop.exec()
        if feedback is not None:
            feedback.canceled.disconnect(reply.abort)
            if feedback.isCanceled():
                reply.deleteLater()
                return self._cancelled_response()

        http_status_code = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error_code = (
            QgsBlockingNetworkRequest.NoError
            if reply.error() == QNetworkReply.NetworkError.NoError
            and (http_status_code is None or int(http_status_code) < 400)
            else QgsBlockingNetworkRequest.NetworkError
        )
        response = HttpResponse(
            error_code=error_code,
            error_message=reply.errorString(),
            reply=self._build_reply_content(reply),
        )
        reply.deleteLater()
        return self._check_response(response, token)

    def put(
        self,
        endpoint: str,
        data: bytes | bytearray | None = None,
        use_auth: bool = True,
        content_type: str = "application/octet-stream",
        *,
        feedback: QgsFeedback | None = None,
    ) -> HttpResponse:
        request, token = self._prepare(endpoint, use_auth, content_type, feedback=feedback)
        if isinstance(request, HttpResponse):
            return request

        body = QByteArray(data) if data else QByteArray()
        if feedback is not None and feedback.isCanceled():
            return self._cancelled_response()
        reply = QgsBlockingNetworkRequest()
        error_code = (
            reply.put(request, body, feedback=feedback)
            if feedback is not None
            else reply.put(request, body)
        )
        return self._check_response(self._build_response(reply, error_code), token)

    def delete(self, endpoint: str, params: dict = None):
        # Implement DELETE request logic here
        raise NotImplementedError("HttpClient.delete() is not implemented yet")
