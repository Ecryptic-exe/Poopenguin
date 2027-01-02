"""User-authorized reads and imports. Never uploads scores or guesses song IDs."""

import asyncio
import json
import math
import os
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select

from chuni_penguin.adapters.chunithm_net.adapter import complete_score_read
from chuni_penguin.adapters.errors import AuthenticationError
from chuni_penguin.database import Cookie, PersonalBest, PlayerSource
from chuni_penguin.services.mixed_scores import (
    ImportCatalog,
    imported_records,
    personal_best,
    play_quality,
    source_key,
)
from chuni_penguin.services.native_scores import (
    AccountChanged,
    PartialScoreSync,
    read_native_scores,
)
from chuni_penguin.services.net_session import (
    begin_net_sync,
    clear_net_session,
    current_net_session,
    finish_net_sync,
    net_identity,
)
from chuni_penguin.services.net_sync import SyncBusy, sync_active, sync_slot


class SourceError(Exception):
    pass


class InvalidSourceCredential(SourceError):
    """The source rejected the submitted credential."""


class CredentialVault:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(Fernet.generate_key())
        try:
            self.cipher = Fernet(path.read_bytes())
        except (ValueError, OSError):
            raise SourceError(
                "無法讀取憑證金鑰；請還原原金鑰，勿刪除後重新產生。"
            ) from None

    def seal(self, token: str) -> str:
        return self.cipher.encrypt(token.encode()).decode()

    def open(self, encrypted: str) -> str:
        try:
            return self.cipher.decrypt(encrypted.encode()).decode()
        except InvalidToken:
            raise SourceError("憑證金鑰不符，請重新綁定此來源。") from None


def clean_records(rows, *, chunilib=False):
    if not isinstance(rows, list) or len(rows) > 20000:
        raise SourceError("成績資料格式不正確。")
    difficulties = {
        "Basic": "BAS",
        "Advanced": "ADV",
        "Expert": "EXP",
        "Master": "MAS",
        "Ultima": "ULT",
    }
    records = {}
    for raw in rows:
        if not isinstance(raw, dict):
            raise SourceError("成績列格式不正確。")
        value = raw.get("score")
        if type(value) is not int or not 0 <= value <= 1010000:
            raise SourceError("成績分數超出範圍。")
        played = raw.get("is_played", raw.get("isPlayed") if chunilib else None)
        if played is False or (value == 0 and played is not True):
            continue
        native = raw.get("idx", raw.get("id")) if chunilib else raw.get("id")
        diff = raw.get("difficulty", raw.get("diff")) if chunilib else raw.get("diff")
        if isinstance(diff, str):
            diff = difficulties.get(diff.strip().capitalize(), diff.strip().upper())
        if (
            not isinstance(native, (str, int))
            or isinstance(native, bool)
            or not str(native).strip()
            or len(str(native)) > 128
            or diff not in ("BAS", "ADV", "EXP", "MAS", "ULT")
        ):
            raise SourceError("成績缺少來源譜面 ID 或有效難度。")
        title = raw.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 500:
            raise SourceError("成績曲名格式不正確。")
        row = {"id": str(native).strip(), "diff": diff, "score": value, "title": title}
        # Keep only this allowlist. No cookies, names, arbitrary JSON or tokens.
        for name in ("is_clear", "is_fullcombo", "is_alljustice", "updated_at"):
            v = raw.get(name)
            if name == "updated_at" and isinstance(v, str) and len(v) < 64:
                row[name] = v
            elif name != "updated_at" and type(v) is bool:
                row[name] = v
        if chunilib:
            for field, camel in (
                ("is_clear", "isClear"),
                ("is_fullcombo", "isFullCombo"),
                ("is_alljustice", "isAllJustice"),
            ):
                if type(raw.get(camel)) is bool:
                    row[field] = raw[camel]
        constant = raw.get("const")
        if (
            not chunilib
            and raw.get("is_const_unknown") is False
            and type(constant) in (int, float)
            and math.isfinite(constant)
            and 0 < constant < 20
        ):
            row["source_const"] = constant
        key = (source_key(row["id"], chunilib=chunilib), diff)
        if key not in records or play_quality(row) > play_quality(records[key]):
            records[key] = row
    return list(records.values())


class PlayerSourceService:
    def __init__(self, database, *, vault_path=Path("data/.vault.key"), transport=None):
        self.database = database
        self.vault_path = vault_path
        self.transport = transport
        self.locks = defaultdict(asyncio.Lock)
        self._vault = None

    @property
    def vault(self):
        if self._vault is None:
            self._vault = CredentialVault(self.vault_path)
        return self._vault

    async def get(self, user_id, source):
        async with self.database.read_sessionmaker() as session:
            return await session.get(PlayerSource, (user_id, source))

    def native_sync_active(self, user_id: int) -> bool:
        return sync_active(self.database, user_id)

    async def sync_native(self, user_id: int, source: str, network):
        if source != "net":
            raise SourceError("CHUNITHM-NET is required.")
        try:
            with sync_slot(self.database, user_id):
                return await self._sync_net(user_id, network)
        except SyncBusy:
            raise SourceError(
                "A sync is already in progress. Wait for it to finish."
            ) from None

    async def _sync_net(self, user_id, network):
        source = "net"
        key = (user_id, source)

        ticket = begin_net_sync(self.database, user_id)
        login = select(Cookie.cookie).where(Cookie.discord_id == user_id)
        async with self.database.read_sessionmaker() as db:
            original = net_identity(await db.scalar(login))
        refreshed = profile = None

        def same_login(identity):
            return identity == original or (
                refreshed is not None and identity == refreshed
            )

        async def validate_write(db):
            # The network context may close before the queued batch is saved.
            # A new login with the same cookie must also invalidate this sync.
            if db is not None and not same_login(net_identity(await db.scalar(login))):
                raise AccountChanged
            if current_net_session(self.database, user_id) is not ticket:
                raise AccountChanged

        async def save_status(status, *, rejected=False):
            async def write(db):
                row = await db.get(PlayerSource, key)
                identity = net_identity(await db.scalar(login))
                current = current_net_session(self.database, user_id)
                marked_expired = (
                    rejected
                    and current is not None
                    and current.rejected
                    and current.identity == identity
                )
                if not same_login(identity) or (
                    current is not ticket and not marked_expired
                ):
                    return False, None
                if row is None:
                    row = PlayerSource(discord_id=user_id, source=source)
                    db.add(row)
                row.status = status
                if status == "synced":
                    row.synced_at = datetime.now(UTC).isoformat()
                return True, identity

            pending = self.database.writer.execute_fn(write)
            try:
                accepted, identity = await asyncio.shield(pending)
            except asyncio.CancelledError:
                await pending
                raise
            if not accepted or (
                status == "synced"
                and current_net_session(self.database, user_id) is not ticket
            ):
                if status == "synced":
                    raise AccountChanged
                return
            finish_net_sync(
                self.database,
                user_id,
                ticket,
                identity,
                completed=status == "synced",
                rejected=rejected,
                profile=profile,
            )

        try:
            async with (
                asyncio.timeout(720),
                complete_score_read(validate_write=validate_write),
                network as client,
            ):
                if client.discord_id != user_id:
                    raise SourceError("Only your own NET account can be synced.")
                try:
                    profile, recent, bests = await read_native_scores(client)
                finally:
                    refreshed = net_identity(getattr(client, "lwp_cookie_jar", None))
                if not bests:
                    async with self.database.read_sessionmaker() as session:
                        previous = await session.scalar(
                            select(PersonalBest.song_id)
                            .where(
                                PersonalBest.discord_id == user_id,
                                PersonalBest.network == client.NAME,
                            )
                            .limit(1)
                        )
                    if previous is not None:
                        raise PartialScoreSync(client.NAME, recent, None)
        except asyncio.CancelledError:
            await save_status("failed")
            raise
        except PartialScoreSync as error:
            if isinstance(error.__cause__, AuthenticationError):
                await save_status("failed", rejected=True)
                raise error.__cause__ from None
            await save_status("partial; recent scores read")
            raise
        except AccountChanged:
            raise
        except AuthenticationError:
            await save_status("failed", rejected=True)
            raise
        except Exception:
            await save_status("failed")
            raise
        else:
            await save_status("synced")
            return client.NAME, recent, bests

    async def sync_chunirec(self, user_id, *, token=None, region="jp2"):
        # Stale controls must not open a saved credential or replace an import.
        raise SourceError("Only CHUNITHM-NET synchronization is available.")

    async def import_chunilib(self, user_id, raw: bytes):
        if len(raw) > 5 * 1024 * 1024:
            raise SourceError("匯出檔不可超過 5 MiB。")
        try:
            obj = json.loads(raw.decode("utf-8-sig"))
        except (ValueError, UnicodeError):
            raise SourceError("匯出檔不是有效 JSON。") from None
        if not isinstance(obj, dict):
            raise SourceError("需要 CHUNITHM player-data 匯出檔。")
        payload = {
            "records": clean_records(obj.get("score"), chunilib=True),
            "history_supported": False,
            "rating": None,
            "account_id": "user-supplied-export",
        }
        if not payload["records"]:
            raise SourceError("匯出檔沒有已遊玩成績。")
        async with self.locks[user_id]:
            await self._save(user_id, "chunilib:export", payload, None)
        return payload

    async def _save(self, user_id, source, payload, credential):
        async with self.database.read_sessionmaker() as session:
            catalog = await ImportCatalog.load(
                session, include_chunilib=source == "chunilib:export"
            )
        catalog.bind(source, payload)
        now = datetime.now(UTC).isoformat()

        async def write(session):
            await session.execute(
                delete(PersonalBest).where(
                    PersonalBest.discord_id == user_id, PersonalBest.network == source
                )
            )
            for record in payload["records"]:
                if record["song_id"] is None:
                    continue
                session.add(personal_best(user_id, source, record))
            await session.merge(
                PlayerSource(
                    discord_id=user_id,
                    source=source,
                    credential=credential,
                    payload=json.dumps(payload, ensure_ascii=False),
                    synced_at=now,
                    status="synced",
                )
            )

        # Shield queue completion while holding the lock: unlink cannot race a canceled sync.
        task = self.database.writer.execute_fn(write)
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    async def unlink(self, user_id, source):
        async with self.locks[user_id]:

            async def write(session):
                await session.execute(
                    delete(PlayerSource).where(
                        PlayerSource.discord_id == user_id,
                        PlayerSource.source == source,
                    )
                )
                await session.execute(
                    delete(PersonalBest).where(
                        PersonalBest.discord_id == user_id,
                        PersonalBest.network == source,
                    )
                )

            from chuni_penguin.services.net_scores import invalidate_net_database

            pending = self.database.writer.execute_fn(write)
            try:
                await asyncio.shield(pending)
            except asyncio.CancelledError:
                await pending
                raise
            finally:
                invalidate_net_database(self.database, user_id)
                if source == "net":
                    clear_net_session(self.database, user_id)

    async def records(self, user_id, source):
        if source in ("chunilib:export", "mixed"):
            async with self.database.read_sessionmaker() as session:
                projected = await imported_records(session, user_id, source)
            if projected is not None:
                return projected
        else:
            row = await self.get(user_id, source)
            if row is not None and row.payload is not None:
                return json.loads(row.payload), row
        raise SourceError("此來源尚無成績，請從 /account 同步或匯入。")
