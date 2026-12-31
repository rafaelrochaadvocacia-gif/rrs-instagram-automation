"""
Transforma cada artigo novo do blog em um carrossel para o Instagram (e a Pagina do
Facebook vinculada), com revisao automatica antes da publicacao.

Fluxo de cada execucao (workflow blog_to_carousel.yml, diario):
  1. Se existir o arquivo PAUSAR na raiz do repositorio, nao faz nada.
  2. Le o feed do blog e separa os artigos ainda nao registrados em state/blog_posts.json.
  3. Escolhe a conta pela categoria do artigo (config/blog_pipeline.json) e processa no
     maximo N artigos por conta por execucao -- os demais ficam para as proximas.
  4. Redator (Claude) escreve o carrossel so com base no artigo; o carrossel e renderizado;
     o revisor (outra chamada do Claude) confere texto e imagens. Se reprovar, o redator
     corrige e o ciclo se repete ate review_max_rounds vezes.
  5. Modo "automatico" + aprovado: publica no Instagram e no Facebook.
     Modo "sombra", ou reprovado: deixa em drafts/pending/ e abre uma issue no GitHub
     pedindo a decisao de Rafael (a issue chega por e-mail).
  6. Fila de artigos antigos (state/backlog.json, {conta: [links em ordem]}): conta sem
     rascunho pendente e que nao gerou nada nesta execucao recebe o primeiro link ainda nao
     processado. Artigos novos do feed tem prioridade.

Uso:
  python blog_to_carousel.py             -> execucao normal
  python blog_to_carousel.py --baseline  -> marca todos os artigos atuais do feed como ja
                                            vistos, sem gerar nada (usar uma vez, na instalacao)
Variavel opcional FORCE_POST_URL: processa esse artigo do blog (no feed ou nao) mesmo que ja
registrado.
"""
import json
import os
import sys
import tempfile
import traceback
from datetime import datetime, timezone

import requests

from blog_source import fetch_article_text, fetch_feed, fetch_post, normalize_url
from generate_content import (OWNER_DECISIONS, SYSTEM_PROMPT, _run_claude_code, ensure_in_caption,
                              expand_ir, follow_cta, load_manual, parse_json_reply, signing_rules)
from publish_draft import facebook_caption
from publish_instagram import redact, upload_to_cloudinary
from reel_script import reel_markdown, write_reel
from render_carousel import render_carousel
from review_carousel import NON_READ_TOOLS, format_feedback, review_carousel

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PIPELINE_CONFIG = os.path.join(ROOT, "config", "blog_pipeline.json")
ACCOUNTS_CONFIG = os.path.join(ROOT, "config", "accounts.json")
STATE_PATH = os.path.join(ROOT, "state", "blog_posts.json")
BACKLOG_PATH = os.path.join(ROOT, "state", "backlog.json")
PENDING_DIR = os.path.join(ROOT, "drafts", "pending")
PAUSE_FILE = os.path.join(ROOT, "PAUSAR")
MAX_ATTEMPTS = 3
# Status que impedem a fila de repetir um artigo. "baseline", "ignorado" e "sem_conta" nao
# geraram carrossel, entao a fila pode processa-los.
BACKLOG_DONE = {"publicado", "aguardando_aprovacao", "reprovado"}

WRITER_PROMPT_TEMPLATE = """Transforme o artigo do blog abaixo em um carrossel de Instagram \
(8 a 10 slides) para a conta {page_name} (@{ig_username}), area "{practice_area}". O mesmo \
carrossel tambem sera publicado na Pagina do Facebook da conta.

FONTE UNICA: use SOMENTE informacoes que estao no artigo. Nao acrescente lei, artigo, sumula, \
prazo, valor, percentual, data, requisito ou documento que nao esteja nele, e nao transforme em \
regra obrigatoria o que o artigo trata como possibilidade. Selecione o que for mais util e \
interessante para quem rola o feed -- o carrossel nao precisa (nem deve) resumir o artigo inteiro.

{author_line}
Regra de assinatura da legenda: {signing_instruction}

LEGENDA (campo "caption"), em paragrafos curtos separados por linha em branco (\\n\\n):
(0) primeira linha, sozinha: "📌 {article_title}"; (1) abertura: os primeiros 125 caracteres trazem o termo que a pessoa pesquisa e a duvida \
principal; (2) 3 a 6 linhas resumindo o conteudo, com a base legal que consta no artigo; (3) este \
paragrafo, exatamente assim: "{cta}"; (4) uma frase avisando que o artigo completo esta no blog e \
pode ser lido pelo QR Code do ultimo slide; (5) assinatura conforme a regra acima, com o numero da \
OAB; (6) ultima linha com 3 a 5 hashtags especificas. Nao coloque link nem endereco de site na \
legenda.

CAPA (campo "cover_options"): a capa NAO e o titulo do artigo. Escreva 3 opcoes de capa atrativas, \
cada uma com uma formula DIFERENTE, escolhida entre: "situação + virada", "pergunta do cliente", \
"número ou prazo", "mito x verdade", "personagem" ("Imagine a dona Maria, 65 anos..."). Cada opcao \
tem dois niveis: "main", linha principal forte, de ate 10 palavras; e "sub", linha de apoio curta \
que faz a pessoa arrastar. Use somente fatos do artigo (fato, numero, prazo, a duvida do cliente), \
dentro das regras da OAB: sem promessa, sem medo, sem inimigo.

SLIDES: o slide 1 e a capa, montada automaticamente a partir da opcao escolhida pelo revisor: \
devolva-o no JSON com headline e body vazios. O slide 2 deve funcionar com qualquer uma das 3 \
opcoes, sem repetir a capa. Ele e a "segunda capa" e deve funcionar sozinho: uma pessoa hipotetica apresentada com "Imagine...", um \
numero concreto do artigo ou a propria pergunta do cliente. Slides do meio: headline curto + body \
de 1-2 frases, UMA ideia por slide, no maximo 30 a 40 palavras por slide (headline + body). \
Numeros, prazos e artigos de lei somente os que estao no artigo. Sem medo, sem inimigo, sem \
promessa. Pode usar narrativa com personagem ("Imagine a dona Maria, 65 anos..."), SEM rotulo \
"exemplo ficticio", nunca caso real e nunca com desfecho vitorioso. Ultimo slide: headline curto de \
sintese e body exatamente "{cta}" (nunca "comente PALAVRA" nem convite a contratar ou chamar) -- a \
parte de baixo desse slide e ocupada automaticamente \
pelo QR Code do artigo e pela assinatura, entao nao escreva no slide "escaneie o QR Code" nem \
repita a assinatura.
{feedback_block}
Nao use ferramentas: responda diretamente, numa unica mensagem, apenas com o JSON.
Formato de resposta (JSON estrito, sem markdown):
{{"topic": "tema em poucas palavras", "cover_options": [{{"formula": "...", "main": "...", "sub": "..."}}], \
"slides": [{{"headline": "...", "body": "..."}}], "caption": "..."}}
"cover_options" tem exatamente 3 itens.

ARTIGO -- "{article_title}":
{article_text}

MANUAL DE CONTEUDO DO ESCRITORIO (siga como regra)
Ele prevalece sobre as estrategias de copywriting do system prompt. Os exemplos do manual nao sao \
fonte de fatos: a unica fonte e o artigo acima.
{manual}

{owner_decisions}"""

FEEDBACK_BLOCK = """
VERSAO ANTERIOR (reprovada pelo revisor):
{previous}

{feedback}
"""


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def account_for_post(post: dict, cfg: dict) -> str | None:
    title = post["title"].lower()
    for rule in cfg["category_map"]:
        if not set(rule["categories"]) & set(post["categories"]):
            continue
        keywords = rule.get("title_keywords")
        if keywords and not any(k.lower() in title for k in keywords):
            continue
        return rule["account"]
    return None


def cover_slide(option: dict) -> dict:
    return {"headline": option["main"], "sub": option["sub"], "body": ""}


def title_first(caption: str, title: str) -> str:
    """O titulo do artigo (que nao e mais a capa) abre a legenda."""
    first, _, rest = caption.strip().partition("\n")
    if first.lstrip("📌 ").strip() in (title, expand_ir(title)):
        caption = rest.strip()
    return f"📌 {title}\n\n{caption.strip()}"


def write_carousel(account, post, article_text, model, previous=None, feedback=""):
    author_line, signing_instruction = signing_rules(account)
    feedback_block = ""
    if previous:
        feedback_block = FEEDBACK_BLOCK.format(
            previous=json.dumps(previous, ensure_ascii=False, indent=2), feedback=feedback
        )
    prompt = WRITER_PROMPT_TEMPLATE.format(
        page_name=account["page_name"],
        ig_username=account["ig_username"],
        practice_area=account["practice_area"],
        author_line=author_line,
        signing_instruction=signing_instruction,
        feedback_block=feedback_block,
        article_title=post["title"],
        article_text=article_text,
        manual=load_manual(),
        owner_decisions=OWNER_DECISIONS,
        cta=follow_cta(account),
    )
    content =parse_json_reply(_run_claude_code(
        SYSTEM_PROMPT, prompt, timeout=300, model=model, disallowed_tools=",".join(NON_READ_TOOLS + ["Read"]),
    ))
    if not 5 <= len(content.get("slides", [])) <= 10:
        raise ValueError(f"Redator devolveu {len(content.get('slides', []))} slides (esperado 8 a 10)")
    options = content.get("cover_options") or []
    options = [{k: expand_ir(" ".join(str(o.get(k) or "").split())) for k in ("formula", "main", "sub")}
               for o in options[:3]]
    if len(options) != 3 or not all(o["main"] and o["sub"] for o in options):
        raise ValueError("Redator nao devolveu 3 opcoes de capa com linha principal e linha de apoio")
    content["cover_options"] = options
    content["topic"] = expand_ir(content.get("topic") or post["title"])
    for slide in content["slides"]:
        for k in ("headline", "body"):
            slide[k] = expand_ir(slide.get(k) or "")
    content["slides"][0] = cover_slide(options[0])
    cta = follow_cta(account)
    content["slides"][-1]["body"] = cta
    caption = title_first(content["caption"], post["title"])
    content["caption"] = expand_ir(ensure_in_caption(caption, cta, cta))
    content["qr_url"] = post["link"]
    return content


def verify_qr(image_path: str, expected_url: str):
    import cv2

    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread(image_path))
    if decoded != expected_url:
        raise RuntimeError(f"QR Code do ultimo slide leva a '{decoded}', esperado '{expected_url}'")


def open_issue(title: str, body: str):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print(f"[aviso] sem GITHUB_TOKEN/GITHUB_REPOSITORY -- issue nao criada: {title}")
        return None
    resp = requests.post(
        f"https://api.github.com/repos/{repo}/issues",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        json={"title": title, "body": body},
        timeout=30,
    )
    resp.raise_for_status()
    issue = resp.json()
    print(f"[issue] {issue['html_url']}")
    return issue


def review_markdown(review: dict) -> str:
    lines = [f"**Parecer do revisor:** {'APROVADO' if review.get('aprovado') else 'REPROVADO'} "
             f"(nota {review.get('nota', '?')}/10)", "", review.get("resumo", "")]
    if review.get("problemas"):
        lines += ["", "| Onde | Gravidade | Problema | Correção sugerida |", "|---|---|---|---|"]
        for p in review["problemas"]:
            cells = [str(p.get(k, "")).replace("|", "/").replace("\n", " ")
                     for k in ("onde", "gravidade", "descricao", "correcao")]
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def cover_options_markdown(draft: dict) -> str:
    review = draft["review"]
    flags = {f["indice"]: f["motivo"] for f in review.get("cover_flags", [])}
    lines = ["### Capa — 3 opções"]
    for i, o in enumerate(draft["cover_options"]):
        line = f"{i + 1}. **{o['formula']}** — {o['main']} / {o['sub']}"
        if i == draft["cover_best"]:
            line += f"\n   ⭐ escolhida pelo revisor: {review.get('cover_reason') or 'sem justificativa'}"
        if i in flags:
            line += f"\n   ⚠️ fora das regras, segundo o revisor: {flags[i]}"
        lines.append(line)
    lines.append("\nRafael, você pode escolher outra opção ou editar o texto da capa.")
    return "\n".join(lines)


def slides_copy_markdown(slides: list[dict], first: int = 1) -> str:
    lines = []
    for i, slide in enumerate(slides[first - 1:], first):
        if slide.get("sub"):
            slide = {**slide, "body": slide["sub"]}
        headline, body = (" ".join((slide.get(k) or "").split()) for k in ("headline", "body"))
        lines.append(f"**Slide {i}:** {headline}" + (f" — {body}" if body else ""))
    return "\n\n".join(lines)


def reel_issue_section(draft: dict) -> str:
    if draft.get("reel"):
        return reel_markdown(draft["reel"])
    if draft.get("reel_error"):
        return ("### Roteiro do Reels para aprovação\n"
                f"Não foi possível gerar o roteiro: `{draft['reel_error']}`. Peça ao Claude na sessão.")
    return ""


def draft_issue_body(draft: dict, reason: str) -> str:
    images = "\n".join(f"![slide {i}]({u})" for i, u in enumerate(draft["image_urls"], 1))
    return f"""{reason}

**Conta:** {draft['page_name']} (@{draft['ig_username']})
**Artigo:** [{draft['source_post']['title']}]({draft['source_post']['link']})

{review_markdown(draft['review'])}

### Como decidir
- **Aprovar ou pedir ajustes:** responda na sessão do Claude. O Claude faz as edições pelo workflow **Aplicar edição manual no rascunho** e depois publica.
- **Descartar:** aba *Actions* → **Descartar rascunho pendente** → *Run workflow* → conta `{draft['account_key']}`.

Enquanto este rascunho estiver pendente, nenhum outro carrossel desta conta é gerado.

### Copy para aprovação
{cover_options_markdown(draft)}

{slides_copy_markdown(draft['slides'], first=2)}

### Legenda do Instagram
```
{draft['caption']}
```

### Legenda do Facebook
```
{facebook_caption(draft)}
```

{reel_issue_section(draft)}

### Slides
{images}
"""


def process_post(post, account, cfg, mode) -> str:
    key = account["key"]
    print(f"\n[{key}] artigo: {post['title']}")
    article_text = fetch_article_text(post["link"])

    content = write_carousel(account, post, article_text, cfg["writer_model"])
    rounds = []
    with tempfile.TemporaryDirectory() as tmp_dir:
        for round_no in range(cfg["review_max_rounds"] + 1):
            out_dir = os.path.join(tmp_dir, f"v{round_no}")
            os.makedirs(out_dir)
            image_paths = render_carousel(content, account, out_dir)
            verify_qr(image_paths[-1], post["link"])
            # As 3 capas sao renderizadas para o revisor escolher vendo o resultado.
            cover_paths = [
                render_carousel({**content, "slides": [cover_slide(o)] + content["slides"][1:]}, account,
                                os.path.join(out_dir, f"capa{i}"), only_cover=True)[0]
                for i, o in enumerate(content["cover_options"])
            ]
            review = review_carousel(account, post, article_text, content,
                                     cover_paths + image_paths[1:], cfg["reviewer_model"])
            best = review["cover_best"]
            content["slides"][0] = cover_slide(content["cover_options"][best])
            image_paths[0] = cover_paths[best]
            rounds.append(review)
            print(f"[{key}] revisao {round_no + 1}: {'aprovado' if review['aprovado'] else 'reprovado'} -- {review.get('resumo', '')}")
            if review["aprovado"] or round_no == cfg["review_max_rounds"]:
                break
            content = write_carousel(account, post, article_text, cfg["writer_model"],
                                     previous=content, feedback=format_feedback(review))

        print(f"[{key}] subindo imagens no Cloudinary...")
        image_urls = [upload_to_cloudinary(p) for p in image_paths]

    draft = {
        "account_key": key,
        "page_name": account["page_name"],
        "ig_username": account["ig_username"],
        "topic": content.get("topic", post["title"]),
        "slides": content["slides"],
        "cover_options": content["cover_options"],
        "cover_best": review["cover_best"],
        "caption": content["caption"],
        "qr_url": post["link"],
        "image_urls": image_urls,
        "generated_at": now_iso(),
        "origin": "blog",
        "mode": mode,
        "source_post": {k: post[k] for k in ("title", "link", "categories")},
        "review": review,
        "review_rounds": len(rounds),
    }
    if review["aprovado"]:
        # O Reels e um extra: se falhar, o carrossel segue normalmente.
        try:
            draft["reel"] = write_reel(account, post, article_text, cfg["writer_model"])
            print(f"[{key}] roteiro do Reels: {draft['reel']['palavras']} palavras")
        except Exception as e:
            draft["reel_error"] = redact(e)[:500]
            print(f"[{key}] AVISO: roteiro do Reels nao gerado: {draft['reel_error']}")
    save_json(os.path.join(PENDING_DIR, f"{key}.json"), draft)

    if review["aprovado"] and mode == "automatico":
        from publish_draft import run as publish_pending

        published = publish_pending(key)
        if published.get("facebook_error"):
            open_issue(f"[{key}] Publicado no Instagram, mas falhou no Facebook",
                       f"Artigo: {post['link']}\n\nErro do Facebook:\n```\n{published['facebook_error']}\n```")
        if draft.get("reel"):
            open_issue(f"[{key}] Roteiro do Reels aguardando aprovação: {draft['topic']}",
                       f"Artigo: {post['link']}\n\n{reel_markdown(draft['reel'])}")
        return "publicado"

    reason = ("Modo sombra: o revisor **aprovou**, mas a publicação aguarda a sua confirmação."
              if review["aprovado"] else
              f"O revisor **reprovou** o carrossel depois de {len(rounds)} rodada(s). Nada foi publicado.")
    issue = open_issue(f"[{key}] Carrossel aguardando decisão: {draft['topic']}", draft_issue_body(draft, reason))
    if issue:
        draft["issue_number"] = issue["number"]
        save_json(os.path.join(PENDING_DIR, f"{key}.json"), draft)
    return "aguardando_aprovacao" if review["aprovado"] else "reprovado"


def run_post(post, account, cfg, state) -> bool:
    """Processa um artigo e grava o resultado em state/. False se falhou."""
    key = account["key"]
    posts_state = state["posts"]
    previous = posts_state.get(post["link"]) or {}
    ok = True
    try:
        status = process_post(post, account, cfg, cfg["mode"])
        posts_state[post["link"]] = {"status": status, "account": key, "title": post["title"], "at": now_iso()}
    except Exception as e:
        ok = False
        record_error(post["link"], post["title"], key, previous, e, posts_state)
    save_json(STATE_PATH, state)
    return ok


def record_error(link, title, key, previous, error, posts_state):
    attempts = previous.get("attempts", 0) + 1 if previous.get("status") == "erro" else 1
    traceback.print_exc()
    posts_state[link] = {"status": "erro", "account": key, "title": title,
                         "attempts": attempts, "error": str(error)[:500], "at": now_iso()}
    if attempts >= MAX_ATTEMPTS:
        open_issue(f"[{key}] Falha ao gerar carrossel do artigo (desisti após {attempts} tentativas)",
                   f"Artigo: {link}\n\nÚltimo erro:\n```\n{str(error)[:1500]}\n```")


def backlog_done(entry: dict) -> bool:
    if entry.get("status") == "erro":
        return entry.get("attempts", 0) >= MAX_ATTEMPTS
    return entry.get("status") in BACKLOG_DONE


def run_backlog(accounts, cfg, state, created: set) -> int:
    """No maximo um artigo antigo por conta livre. Devolve o numero de falhas."""
    posts_state = state["posts"]
    failures = 0
    for key, urls in load_json(BACKLOG_PATH, {}).items():
        account = accounts.get(key)
        if not account or not account.get("enabled", True) or key in created:
            continue
        if os.path.exists(os.path.join(PENDING_DIR, f"{key}.json")):
            continue
        for url in map(normalize_url, urls):
            entry = posts_state.get(url) or {}
            if backlog_done(entry):
                continue
            try:
                post = fetch_post(url)
            except Exception as e:
                failures += 1
                record_error(url, entry.get("title", url), key, entry, e, posts_state)
                break
            routed = account_for_post(post, cfg)
            if routed != key:
                print(f"[{key}] fila: artigo pulado, a categoria {post['categories']} leva a '{routed}': {url}")
                continue
            print(f"[{key}] fila de artigos antigos: {url}")
            if not run_post(post, account, cfg, state):
                failures += 1
            break
    return failures


def main():
    cfg = load_json(PIPELINE_CONFIG)
    accounts = {a["key"]: a for a in load_json(ACCOUNTS_CONFIG)["accounts"]}
    state = load_json(STATE_PATH, {"posts": {}})
    posts_state = state["posts"]
    feed = fetch_feed(cfg["feed_url"])
    print(f"feed: {len(feed)} artigos")

    if "--baseline" in sys.argv:
        for post in feed:
            posts_state.setdefault(post["link"], {"status": "baseline", "title": post["title"], "at": now_iso()})
        save_json(STATE_PATH, state)
        print(f"baseline gravado: {len(posts_state)} artigos marcados como ja vistos")
        return 0

    if os.path.exists(PAUSE_FILE):
        print("Arquivo PAUSAR encontrado -- nada sera gerado ou publicado.")
        return 0

    forced = (os.environ.get("FORCE_POST_URL") or "").strip()
    candidates = list(reversed(feed))
    if forced:
        forced = normalize_url(forced)
        if not any(p["link"] == forced for p in feed):
            if "/post/" not in forced:
                raise SystemExit(f"FORCE_POST_URL nao e o link de um artigo do blog: {forced}")
            candidates = [fetch_post(forced)]

    queue: dict[str, list[dict]] = {}
    for post in candidates:
        if forced and post["link"] != forced:
            continue
        entry = posts_state.get(post["link"])
        retry = entry and entry["status"] == "erro" and entry.get("attempts", 0) < MAX_ATTEMPTS
        if entry and not retry and not forced:
            continue
        key = account_for_post(post, cfg)
        if key is None:
            posts_state[post["link"]] = {"status": "ignorado", "title": post["title"],
                                         "categories": post["categories"], "at": now_iso()}
            continue
        account = accounts.get(key)
        if not account or not account.get("enabled", True):
            posts_state[post["link"]] = {"status": "sem_conta", "account": key, "title": post["title"], "at": now_iso()}
            continue
        queue.setdefault(key, []).append(post)

    failures = 0
    created: set[str] = set()
    for key, posts in queue.items():
        if os.path.exists(os.path.join(PENDING_DIR, f"{key}.json")):
            print(f"[{key}] ja existe rascunho pendente de decisao -- {len(posts)} artigo(s) aguardam a proxima execucao")
            continue
        for post in posts[: cfg["max_per_account_per_run"]]:
            if run_post(post, accounts[key], cfg, state):
                created.add(key)
            else:
                failures += 1

    if not forced:
        failures += run_backlog(accounts, cfg, state, created)

    save_json(STATE_PATH, state)
    if not queue:
        print("Nenhum artigo novo para processar.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
