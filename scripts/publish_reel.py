"""
Publica um Reels ja aprovado: video no Instagram (Reels, tambem no feed) e na Pagina do
Facebook vinculada.

Env vars: ACCOUNT_KEY, REEL_DIR (pasta em reels/), META_SYSTEM_USER_TOKEN,
INSTAGRAM_ACCOUNTS_JSON e CLOUDINARY_*.

A pasta precisa ter video.mp4 e legenda.txt. O registro published_{key}.json e gravado logo
apos o Instagram e impede repetir o post. Falha no Facebook fica no registro e nao e fatal.
"""
import json
import os
from datetime import datetime, timezone

from publish_draft import load_secrets_for_account
from publish_instagram import (
    publish_facebook_reel_or_video,
    publish_reel,
    redact,
    refresh_page_access_token,
    upload_video_to_cloudinary,
)

REELS_DIR = os.path.join(os.path.dirname(__file__), "..", "reels")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save(path: str, record: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)


def run(account_key: str, reel_dir: str):
    if reel_dir in (".", "..") or "/" in reel_dir or "\\" in reel_dir:
        raise SystemExit(f"REEL_DIR deve ser o nome de uma pasta em reels/: {reel_dir}")
    folder = os.path.join(REELS_DIR, reel_dir)
    record_path = os.path.join(folder, f"published_{account_key}.json")
    if os.path.exists(record_path):
        raise SystemExit(
            f"Reels '{reel_dir}' ja publicado para '{account_key}' ({record_path}). "
            "Nada foi feito, para nao duplicar o post."
        )

    video_path = os.path.join(folder, "video.mp4")
    caption_path = os.path.join(folder, "legenda.txt")
    for path in (video_path, caption_path):
        if not os.path.isfile(path):
            raise SystemExit(f"Arquivo do Reels nao encontrado: {path}")
    with open(caption_path, encoding="utf-8-sig") as f:
        caption = f.read().strip()

    record = {"reel": reel_dir, "account_key": account_key, "started_at": _now()}

    # Ate o Instagram publicar, qualquer falha encerra sem registro (pode rodar de novo).
    try:
        secrets = load_secrets_for_account(account_key)
        record["video_url"] = upload_video_to_cloudinary(video_path)
        access_token = refresh_page_access_token(secrets["page_id"], os.environ["META_SYSTEM_USER_TOKEN"])

        print(f"[{account_key}] publicando o Reels no Instagram...")
        record["media_id"] = publish_reel(secrets["ig_business_id"], access_token, record["video_url"], caption)
    except Exception as e:
        raise SystemExit(f"[{account_key}] ERRO: Reels nao publicado no Instagram: {redact(e)[:500]}") from None

    record["published_at"] = _now()
    _save(record_path, record)
    print(f"[{account_key}] Reels publicado no Instagram! media_id={record['media_id']}")

    try:
        record["facebook_video_id"] = publish_facebook_reel_or_video(access_token, record["video_url"], caption)
        record["facebook_published_at"] = _now()
        print(f"[{account_key}] video publicado no Facebook! id={record['facebook_video_id']}")
    except Exception as e:
        record["facebook_error"] = redact(e)[:500]
        print(f"[{account_key}] AVISO: falha ao publicar no Facebook: {record['facebook_error']}")
    _save(record_path, record)

    return record


if __name__ == "__main__":
    key = os.environ.get("ACCOUNT_KEY")
    folder_name = os.environ.get("REEL_DIR")
    if not key or not folder_name:
        raise SystemExit("Defina ACCOUNT_KEY e REEL_DIR (env vars).")
    run(key, folder_name)
