"""Посредник ZenTap: через него компьютер виден из интернета без настройки роутера.

Запускается на своём сервере с настоящим адресом:  python3 relay.py
Компьютер сам подключается сюда и получает порт; кто подключится к этому порту,
того посредник соединяет с компьютером. Данные идут зашифрованными насквозь:
посредник их не читает и пароля не знает.
"""
import asyncio
import json
import secrets
from pathlib import Path

CONTROL, FIRST, LAST = 8700, 20000, 29999


async def pipe(reader, writer):
    """Переливает байты из одного соединения в другое, пока одно из них не закроется."""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


class Relay:
    def __init__(self, book, first=FIRST, last=LAST):
        self.book, self.range = Path(book), range(first, last + 1)
        self.ports = json.loads(self.book.read_text()) if self.book.exists() else {}  # ключ компьютера → его порт
        self.waiting, self.live = {}, {}

    def port_for(self, key):
        """Порт компьютера: один и тот же при каждом подключении, поэтому ID не меняется."""
        if key not in self.ports:
            free = [p for p in self.range if p not in self.ports.values()]
            if not free:
                return None
            self.ports[key] = secrets.choice(free)
            self.book.write_text(json.dumps(self.ports))
        return self.ports[key]

    async def control(self, reader, writer):
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
        except (OSError, TimeoutError):
            return writer.close()
        word, _, value = line.decode(errors="replace").strip().partition(" ")
        if word == "DATA" and value in self.waiting:
            return self.waiting.pop(value).set_result((reader, writer))
        port = self.port_for(value) if word == "HELLO" and len(value) == 32 and value.isalnum() else None
        if not port:
            return writer.close()

        async def guest(guest_reader, guest_writer):
            # shortcut: подключения не считаются и не ограничиваются по частоте; добавить, если сервером станут пользоваться чужие
            token = secrets.token_hex(16)
            answer = self.waiting[token] = asyncio.get_running_loop().create_future()
            try:
                writer.write(f"OPEN {token}\n".encode())
                await writer.drain()
                host_reader, host_writer = await asyncio.wait_for(answer, 10)
            except (OSError, TimeoutError):
                self.waiting.pop(token, None)
                return guest_writer.close()
            await asyncio.gather(pipe(guest_reader, host_writer), pipe(host_reader, guest_writer))

        if value in self.live:  # компьютер подключился заново, а старая связь ещё не заметила обрыва
            self.live.pop(value).close()
        try:
            server = self.live[value] = await asyncio.start_server(guest, "0.0.0.0", port)
        except OSError:
            return writer.close()
        try:
            writer.write(f"PORT {port}\n".encode())
            while await asyncio.wait_for(reader.readline(), 90):  # компьютер шлёт PING каждые 25 секунд
                pass
        except (OSError, TimeoutError):
            pass
        finally:
            server.close()
            if self.live.get(value) is server:
                del self.live[value]
            writer.close()


async def main(book="relay-ports.json", control=CONTROL):
    server = await asyncio.start_server(Relay(book).control, "0.0.0.0", control)
    print(f"Посредник ZenTap слушает порт {control}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
