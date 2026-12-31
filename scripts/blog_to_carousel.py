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
from generate_content import (CAPTION_SAVE_SHARE_CTA, OWNER_DECISIONS, SAVE_SHARE_CTA, SYSTEM_PROMPT,
                              _run_claude_code, caption_follow_cta, caption_signature, ensure_in_caption,
                              expand_ir, follow_cta, load_manual, load_prompt_mestre, parse_json_reply,
                              signing_rules)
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

NIVEL EXIGIDO: o carrossel, a capa e a legenda precisam chegar, no MINIMO, ao nivel do \
PADRAO-OURO escrito pelo Rafael (secao 9 do manual, abaixo). Imite a estrutura, o tom, a densidade, \
os conectores e o ritmo dele; os FATOS vem somente do artigo da vez.

FONTE UNICA: use SOMENTE informacoes que estao no artigo. Nao acrescente lei, artigo, sumula, \
prazo, valor, percentual, data, requisito ou documento que nao esteja nele, e nao transforme em \
regra obrigatoria o que o artigo trata como possibilidade ("em regra", "podem", "pode ser \
considerado"). Selecione o que for mais util para quem rola o feed -- o carrossel nao resume o \
artigo inteiro, ele conta uma historia.

{author_line}
Regra de assinatura da legenda: {signing_instruction}

DIAGNOSTICO (campo "diagnostico", Prompt Mestre 2.3): ANTES da copy, preencha em uma frase curta \
cada item, so com base no artigo: "publico", "duvida_central", "equivoco_comum", \
"informacao_surpreendente", "consequencia_pratica" e "acao". A capa, os slides e a legenda devem \
responder a esse diagnostico. Ele e interno (nao e publicado).

PRECISAO JURIDICA (Prompt Mestre 2.10): nao invente leis nem julgados; diferencie regra geral, \
excecao e entendimento dos tribunais; nunca garanta resultado. A legenda complementa o carrossel \
(acrescenta condicao, cuidado ou contexto do artigo), sem so repetir os slides, mantendo a \
estrutura do padrao-ouro abaixo.

CAPA (campo "cover_options"): 3 opcoes, TODAS sobre o TEMA PRINCIPAL do artigo (nunca sobre um \
tema secundario dele). A melhor capa e a pergunta clara que o publico realmente pesquisa -- pode \
ficar proxima do titulo do artigo. Cada opcao usa um angulo diferente ("pergunta do publico", \
"situação + virada", "número ou prazo", "mito x verdade", "personagem") e tem dois niveis: "main", \
linha principal de ate 10 palavras (ex.: "Previdência privada entra na partilha do divórcio?"); \
"sub", linha de apoio que mostra o que esta em jogo (ex.: "O tipo de plano pode mudar o resultado \
da partilha."). Sem sensacionalismo, promessa, medo ou inimigo.

SLIDES -- de 8 a 10, conforme o conteudo pedir (nao estique so para chegar a 10); a historia \
(manual 3.3), na ordem:
1. capa: devolva {{"headline": "", "sub": "", "body": ""}} (e montada automaticamente com a opcao \
escolhida pelo revisor; o slide 2 deve funcionar com qualquer uma das 3);
2. exemplo: headline do tipo "Vamos a um exemplo?"; personagem hipotetico nomeado numa situacao \
concreta tirada do artigo, em 2-3 paragrafos, terminando com a DUVIDA dele em negrito \
(SEM rotulo "exemplo ficticio", nunca caso real, nunca desfecho vitorioso nem valores recebidos);
3. regra-base: a regra geral e por que ela nao basta;
4 a 7. revelacoes, uma por slide: cada tipo/regra; um slide de "por que" ("Mas por que...?"); a \
quebra de expectativa ("A regra e diferente"); a surpresa ("E atenção:");
8. o erro que pode passar despercebido ("Imagine negociar sem considerar..."), a consequencia e \
o que fazer;
9. (penultimo slide) checklist "Antes de ..., confira:" com 4 a 6 itens "✔ " e uma frase final em negrito;
10. (ultimo slide) encerramento: headline com afirmacao de sintese (pode ter "!"); body com 1 paragrafo de \
sintese, a pergunta empatica em negrito ligada a situacao do publico + uma frase informativa \
("**Está passando por um divórcio?** Não deixe de verificar..."), depois "{save_share}" e \
"{cta}" em paragrafos proprios. NAO escreva assinatura, OAB, "QR Code" nem "leia o artigo" nesse \
slide: o rodape com QR Code e assinatura e automatico.
Com menos revelacoes no artigo, junte etapas (minimo 8 slides), mas mantenha a ordem.

CADA SLIDE DO MEIO (do 2 ao penultimo):
- "headline": um passo da historia, nao um rotulo seco: pergunta que o leitor faria ("Mas por \
que esses planos podem ser divididos?", "E o FGTS? Tem outro detalhe importante"), revelacao \
("Fundo de pensão: a regra é diferente") ou alerta ("Um erro pode passar despercebido na \
partilha"). Ate cerca de 9 palavras, em caixa normal (o layout cuida do estilo).
- "body": 2 a 4 paragrafos curtos, cerca de 40 a 70 palavras no total (checklist ate ~80), \
explicando em linguagem simples o que, por que e o que muda para o leitor. Ligue as ideias com \
conectores ("Mas", "Ou seja", "Por isso", "Isso porque", "Já", "E atenção:"). Slide com uma frase \
solta ou telegrafica e reprovado.
- EXATAMENTE uma frase-sintese em negrito (**...**) por slide -- normalmente a ultima; no slide 2 \
e a duvida do personagem.
- SEM numero de artigo de lei, inciso, REsp, sumula ou lei nos slides ("art. 1.659", "REsp...", \
"Lei 8.213"): diga "O STJ entende que...", "a legislacao preve excecoes". As citacoes ficam no \
artigo do blog.
FORMATO DO BODY: paragrafos separados por "\\n\\n"; itens de checklist em linhas proprias \
(separadas por "\\n") comecando com "✔ "; negrito so com **...**. Sem outros marcadores, sem \
emoji, sem caixa alta em frase inteira. Exemplo de um slide no formato certo:
{{"headline": "Mas por que esses planos podem ser divididos?", "body": "Na fase de acumulação, o \
titular pode realizar aportes e resgates.\\n\\nOu seja, os valores possuem características de \
investimento financeiro, e não apenas de benefício previdenciário.\\n\\n**É essa diferença que \
ajuda a explicar por que a previdência aberta pode entrar na partilha.**"}}

LEGENDA (campo "caption"), na estrutura do padrao-ouro (manual 3.7), em paragrafos curtos \
separados por linha em branco (\\n\\n):
(1) a pergunta da capa + uma resposta-teaser com "!" (os primeiros 125 caracteres trazem o termo \
pesquisado); (2) "Muitas pessoas não sabem, mas ..." com o ponto central; (3) uma linha de \
contexto terminando com dois-pontos; (4) lista de 3 a 5 regras, uma por linha (separadas por \
"\\n"), cada uma comecando com "• "; (5) por que importa ("Por isso, antes de ..., é importante \
..."); (6) "Um detalhe que passa despercebido hoje pode fazer diferença ..." (adaptado ao tema); \
(7) pergunta empatica ("Está passando por ...?") + uma frase informativa; (8) exatamente \
"{caption_save_share}"; (9) exatamente "{caption_cta}"; (10) assinatura em 3 linhas conforme a \
regra acima; (11) ultima linha com 3 a 5 hashtags especificas.
NAO PODE na legenda: linha com o titulo do artigo ou "📌"; frase sobre QR Code ou "artigo \
completo no blog"; link ou endereco de site (no Facebook o link entra sozinho); numero de lei, \
REsp ou sumula; mais de 3 emojis.

Sempre: sem medo, sem inimigo, sem promessa, sem "comente PALAVRA", sem convite a contratar ou \
chamar no direct. Escreva "Imposto de Renda" por extenso, nunca "IR".
{feedback_block}
Nao use ferramentas: responda diretamente, numa unica mensagem, apenas com o JSON.
Formato de resposta (JSON estrito, sem markdown em volta):
{{"diagnostico": {{"publico": "...", "duvida_central": "...", "equivoco_comum": "...", \
"informacao_surpreendente": "...", "consequencia_pratica": "...", "acao": "..."}}, \
"topic": "tema em poucas palavras", "cover_options":[{{"formula": "...", "main": "...", "sub": "..."}}], \
"slides": [{{"headline": "...", "body": "..."}}], "caption": "..."}}
"cover_options" tem exatamente 3 itens.

ARTIGO -- "{article_title}":
{article_text}

PROMPT MESTRE (CAMADA BASE)
{prompt_mestre}

MANUAL DE CONTEUDO DO ESCRITORIO (siga como regra; a secao 9 e o padrao-ouro)
Ele prevalece sobre as estrategias de copywriting do system prompt. Os exemplos do manual, \
inclusive o padrao-ouro, nao sao fonte de fatos: a unica fonte e o artigo acima.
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


def closing_body(body: str, account: dict) -> str:
    """Ultimo slide: tira assinatura/OAB/QR escritos pelo redator (o rodape e automatico) e
    garante os convites de salvar/compartilhar e de seguir."""
    blocked = [account.get("author_oab"), account.get("author_name"), "QR Code", "QR code"]
    paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
    paragraphs = [p for p in paragraphs if not any(b and b in p for b in blocked)]
    if not any("salve" in p.lower() for p in paragraphs):
        paragraphs.append(SAVE_SHARE_CTA)
    if f"@{account['ig_username']}" not in " ".join(paragraphs):
        paragraphs.append(follow_cta(account))
    return "\n\n".join(paragraphs)


def finish_caption(caption: str, account: dict) -> str:
    """Rede de seguranca da legenda: convite para seguir e assinatura de 3 linhas com OAB."""
    caption = caption.strip()
    follow = caption_follow_cta(account)
    caption = ensure_in_caption(caption, f"Siga @{account['ig_username']}", follow)
    if account.get("author_oab"):
        caption = ensure_in_caption(caption, account["author_oab"], caption_signature(account))
    return caption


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
        prompt_mestre=load_prompt_mestre(),
        owner_decisions=OWNER_DECISIONS,
        cta=follow_cta(account),
        save_share=SAVE_SHARE_CTA,
        caption_save_share=CAPTION_SAVE_SHARE_CTA,
        caption_cta=caption_follow_cta(account),
    )
    content = parse_json_reply(_run_claude_code(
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
    diagnosis = content.get("diagnostico")
    content["diagnostico"] = {
        k: expand_ir(" ".join(str(v).split())) for k, v in diagnosis.items() if v
    } if isinstance(diagnosis, dict) else {}
    content["topic"] = expand_ir(content.get("topic") or post["title"])
    for slide in content["slides"]:
        for k in ("headline", "body"):
            slide[k] = expand_ir(slide.get(k) or "")
    content["slides"][0] = cover_slide(options[0])
    content["slides"][-1]["body"] = closing_body(content["slides"][-1]["body"], account)
    content["caption"] = expand_ir(finish_caption(content["caption"], account))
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


def diagnosis_markdown(diagnosis: dict) -> str:
    """Diagnostico estrategico do redator, recolhido na issue (vazio em rascunhos antigos)."""
    if not diagnosis:
        return ""
    items = "\n".join(f"- **{k.replace('_', ' ')}:** {v}" for k, v in diagnosis.items())
    return f"<details><summary>Diagnóstico estratégico</summary>\n\n{items}\n\n</details>"


def slides_copy_markdown(slides: list[dict], first: int = 1) -> str:
    """Copy dos slides para a issue, preservando paragrafos, checklist e negrito."""
    blocks = []
    for i, slide in enumerate(slides[first - 1:], first):
        body = slide.get("sub") or slide.get("body") or ""
        headline = " ".join((slide.get("headline") or "").split())
        lines = [" ".join(line.split()) for line in body.split("\n")]
        text = "  \n".join(line for line in lines if line)
        blocks.append(f"**Slide {i} — {headline}**" + (f"  \n{text}" if text else ""))
    return "\n\n".join(blocks)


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
{diagnosis_markdown(draft.get('diagnostico'))}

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
        "diagnostico": content.get("diagnostico", {}),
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
            draft["reel"] = write_reel(account, post, article_text, cfg["writer_model"], carousel=content)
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
