from typing import Final

from qgis.core import QgsFeedback

from ..config.http_client import HttpClient
from ..config.model.http_response import HttpResponse, HttpResponseError
from .models.metadata_asset import MetadataAssetRequest, MetadataAssetResponse
from .models.upload_complete import UploadCompleteResponse
from .models.upload_file import UploadFileResponse


class AssetRepository:
    def __init__(self, http_client: HttpClient):
        self._http_client: Final[HttpClient] = http_client

    def create_metadata_asset(
        self, metadata_asset: MetadataAssetRequest, *, feedback: QgsFeedback | None = None
    ) -> MetadataAssetResponse:
        response: Final[HttpResponse] = self._http_client.post(
            endpoint="/functions/v1/assets", payload=metadata_asset.to_json(), feedback=feedback
        )

        if not response.is_success():
            error: Final[HttpResponseError] = HttpResponseError.from_response(response)
            return MetadataAssetResponse(
                asset_id="",
                storage_bucket="",
                storage_path="",
                signed_upload_url="",
                expired_at="",
                error=error,
            )

        data: Final[dict] = response.content_json() or {}
        return MetadataAssetResponse(
            asset_id=data.get("assetId", ""),
            storage_bucket=data.get("storageBucket", ""),
            storage_path=data.get("storagePath", ""),
            signed_upload_url=data.get("signedUploadUrl", ""),
            expired_at=data.get("expiredAt", ""),
            error=None,
        )

    def upload_file(
        self, file: bytes, upload_url: str, *, feedback: QgsFeedback | None = None
    ) -> UploadFileResponse:
        response: Final[HttpResponse] = self._http_client.put(
            endpoint=upload_url,
            data=file,
            use_auth=False,
            content_type="image/jpeg",
            feedback=feedback,
        )

        if not response.is_success():
            error: Final[HttpResponseError] = HttpResponseError.from_response(response)
            return UploadFileResponse(key="", error=error)

        data: Final[dict] = response.content_json() or {}
        return UploadFileResponse(key=data.get("Key", ""), error=None)

    def complete_upload(
        self, asset_id: str, *, feedback: QgsFeedback | None = None
    ) -> UploadCompleteResponse:
        response: Final[HttpResponse] = self._http_client.post(
            endpoint=f"/functions/v1/assets/{asset_id}/complete", feedback=feedback
        )

        if not response.is_success():
            error: Final[HttpResponseError] = HttpResponseError.from_response(response)
            return UploadCompleteResponse(asset_id=asset_id, message="", error=error)

        data: Final[dict] = response.content_json() or {}
        return UploadCompleteResponse(
            asset_id=asset_id,
            message=data.get("message", ""),
            error=None,
        )
