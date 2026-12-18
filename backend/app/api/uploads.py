"""Limiter les formulaires de capture en RAM, y compris les envois sans Content-Length."""
from fastapi import Request
from fastapi.routing import APIRoute
from starlette.formparsers import MultiPartException, MultiPartParser

from backend.app.security.errors import InputValidationError

FILE_LIMIT = 10 * 1024 * 1024
FORM_LIMIT = 2 * FILE_LIMIT + 64 * 1024


class MemoryParser(MultiPartParser):
    # Le seuil par défaut de Starlette (1 Mio) provoquerait une écriture disque.
    spool_max_size = FORM_LIMIT


async def _bounded_stream(request: Request):
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > FORM_LIMIT:
            raise MultiPartException("Formulaire trop volumineux")
        yield chunk


class CaptureRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def capture(request: Request):
            if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
                raise InputValidationError("Formulaire de capture attendu")
            parser = MemoryParser(request.headers, _bounded_stream(request), max_files=2,
                                  max_fields=8, max_part_size=4096)
            try:
                form = await parser.parse()
            except MultiPartException as exc:
                raise InputValidationError("Envoi invalide ou trop volumineux") from exc
            try:
                if len(form.multi_items()) != len(form):
                    raise InputValidationError("Champ en double")
                # Réutiliser le formulaire borné pour la validation native de FastAPI.
                request._form = form
                return await handle(request)
            finally:
                await form.close()

        return capture
