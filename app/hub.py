"""Hub de WebSockets: administra clientes conectados y cachea el último mensaje
de cada tipo para que un cliente que (re)conecta reciba el estado completo al instante."""
import asyncio
import json
import logging

from fastapi import WebSocket

log = logging.getLogger("hub")


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.last: dict[str, str] = {}  # tipo -> JSON ya serializado

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)
        # Snapshot inicial: el teléfono muestra datos sin esperar al próximo ciclo
        for text in list(self.last.values()):
            await ws.send_text(text)
        log.info("Cliente conectado (%d activos)", len(self.clients))

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)
        log.info("Cliente desconectado (%d activos)", len(self.clients))

    async def broadcast(self, type_: str, data, cache: bool = True) -> None:
        text = json.dumps({"type": type_, "data": data}, separators=(",", ":"))
        if cache:
            self.last[type_] = text
        if not self.clients:
            return

        async def _send(ws: WebSocket) -> None:
            try:
                # Timeout: un teléfono colgado no debe frenar al resto
                await asyncio.wait_for(ws.send_text(text), timeout=3)
            except Exception:
                self.clients.discard(ws)

        await asyncio.gather(*(_send(ws) for ws in list(self.clients)))

    async def send(self, ws: WebSocket, type_: str, data) -> None:
        await ws.send_text(json.dumps({"type": type_, "data": data}, separators=(",", ":")))


hub = Hub()
