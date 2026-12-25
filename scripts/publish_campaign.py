"""
Publica uma campanha de imagem unica (ex.: cartao de Natal) para uma conta:
imagem no feed do Instagram, a mesma imagem e legenda na Pagina do Facebook e um
story no Instagram.

Env vars: ACCOUNT_KEY, CAMPAIGN (pasta em campaigns/), META_SYSTEM_USER_TOKEN,
INSTAGRAM_ACCOUNTS_JSON e CLOUDINARY_*.

A pasta da campanha precisa ter caption.txt, feed_{key}.png e story_{key}.png. O
registro published_{key}.json e gravado logo apos o feed e impede repetir o post.
Falhas no Facebook ou no story ficam no registro e nao interrompem o restante.
"""
import json
import os
from datetime import datetime, timezone

from publish_draft import load_secrets_for_account
from publish_instagram import (
    publish_facebook_photo,
    publish_single_image,
    publish_story,
    redact,
    refresh_page_access_token,
    upload_to_cloudinary,
)

CAMPAIGNS_DIR = os.path.join(os.path.dirname(__file__), "..", "campaigns")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save(path: str, record: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)


def run(account_key: str, campaign: str):
    folder = os.path.join(CAMPAIGNS_DIR, campaign)
    record_path = os.path.join(folder, f"published_{account_key}.json")
    if os.path.exists(record_path):
        raise SystemExit(
            f"Campanha '{campaign}' ja publicada para '{account_key}' ({record_path}). "
            "Nada foi feito, para nao duplicar o post."
        )

    feed_path = os.path.join(folder, f"feed_{account_key}.png")
    story_path = os.path.join(folder, f"story_{account_key}.png")
    caption_path = os.path.join(folder, "caption.txt")
    for path in (caption_path, feed_path, story_path):
        if not os.path.isfile(path):
            raise SystemExit(f"Arquivo da campanha nao encontrado: {path}")
    with open(caption_path, encoding="utf-8-sig") as f:
        caption = f.read().strip()

    record = {"campaign": campaign, "account_key": account_key, "started_at": _now()}

    # Ate o feed sair, qualquer falha encerra sem registro (pode rodar de novo).
    try:
        secrets = load_secrets_for_account(account_key)
        record["feed_image_url"] = upload_to_cloudinary(feed_path)
        record["story_image_url"] = upload_to_cloudinary(story_path)
        access_token = refresh_page_access_token(secrets["page_id"], os.environ["META_SYSTEM_USER_TOKEN"])

        print(f"[{account_key}] publicando no feed do Instagram...")
        record["media_id"] = publish_single_image(
            secrets["ig_business_id"], access_token, record["feed_image_url"], caption
        )
    except Exception as e:
        raise SystemExit(f"[{account_key}] ERRO: feed do Instagram nao publicado: {redact(e)[:500]}") from None

    record["published_at"] = _now()
    _save(record_path, record)
    print(f"[{account_key}] feed publicado! media_id={record['media_id']}")

    steps = (
        ("Facebook", "facebook_post_id", "facebook_error", "facebook_published_at",
         lambda: publish_facebook_photo(access_token, record["feed_image_url"], caption)),
        ("story", "story_id", "story_error", "story_published_at",
         lambda: publish_story(secrets["ig_business_id"], access_token, record["story_image_url"])),
    )
    for name, id_key, error_key, time_key, publish in steps:
        try:
            record[id_key] = publish()
            record[time_key] = _now()
            print(f"[{account_key}] {name} publicado! id={record[id_key]}")
        except Exception as e:
            record[error_key] = redact(e)[:500]
            print(f"[{account_key}] AVISO: falha ao publicar {name}: {record[error_key]}")
        _save(record_path, record)

    return record


if __name__ == "__main__":
    key = os.environ.get("ACCOUNT_KEY")
    campaign_name = os.environ.get("CAMPAIGN")
    if not key or not campaign_name:
        raise SystemExit("Defina ACCOUNT_KEY e CAMPAIGN (env vars).")
    run(key, campaign_name)
