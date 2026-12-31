"""
Roteiro de Reels sem rosto para o mesmo artigo do carrossel, no formato do gerador de video
local do escritorio (tema, cenas[{destaque,texto}], final{narracao,lema}, legenda), mais os
campos "voz" e "account_key". O video e gerado localmente, depois que Rafael aprova o roteiro.
"""
import json

from generate_content import (OWNER_DECISIONS, _run_claude_code, ensure_in_caption, expand_ir,
                              follow_cta, load_manual, parse_json_reply, signing_rules)
from review_carousel import NON_READ_TOOLS

WORDS_PER_SECOND = 2.3
MAX_SECONDS = 60
MAX_WORDS = 135
MIN_SCENES, MAX_SCENES = 4, 9
MAX_HIGHLIGHT_CHARS = 22
MAX_TEXT_CHARS = 160
FEMALE_VOICE_ACCOUNTS = {"previdenciaria", "familia"}
CTA_START = "salve e envie a quem precisa"
CTA_HIGHLIGHT = "SALVE E ENVIE"
FORBIDDEN_TERMS = ("procure um advogado", "contrate", "comente")
LEMA = "Informação para proteger os seus direitos"

REEL_SYSTEM_PROMPT = """Voce escreve roteiros de Reels informativos sem rosto para o escritorio \
Rafael Rocha e Santos Advocacia (Juiz de Fora - MG), seguindo as regras de publicidade da OAB \
(Codigo de Etica, Provimento 205/2021). O conteudo e sobrio e informativo, sem promessa, medo, \
preco ou captacao. Responda somente com JSON valido, sem markdown."""

REEL_PROMPT_TEMPLATE = """Escreva o roteiro de um Reels para a conta {page_name} (@{ig_username}), \
area "{practice_area}", sobre o artigo abaixo.

FONTE UNICA: use SOMENTE informacoes que estao no artigo. Nao acrescente lei, prazo, valor, \
percentual, requisito ou documento que nao esteja nele, e nao transforme possibilidade em regra.

{author_line}
Regra de assinatura da legenda: {signing_instruction}

DURACAO (decisao do Rafael, prevalece sobre a faixa de 25 a 40 s do manual): variavel conforme o \
tema, no MAXIMO {max_seconds} s, ou seja, no maximo {max_words} palavras somando todos os \
"cenas[].texto" e "final.narracao". Use so o necessario.

CENAS: de {min_scenes} a {max_scenes} cenas, uma ideia por cena. "destaque": CAIXA ALTA, ate \
{max_highlight} caracteres. "texto": a frase narrada, ate {max_text} caracteres. A primeira cena e \
o gancho (0 a 3 s), construido a partir do titulo do artigo ou da pergunta principal dele, com o \
tema na primeira frase. A ultima cena tem o texto exatamente: "{cta}"
NAO PODE: "procure um advogado", "contrate", "comente", voz que se apresente como advogado ou \
cliente. Pode usar personagem hipotetico ("Imagine a dona Maria, 65 anos..."), nunca caso real e \
nunca com desfecho vitorioso.

"final.narracao": assinatura curta do escritorio; "final.lema": "{lema}".
"legenda": paragrafos curtos separados por \\n\\n; os primeiros 125 caracteres trazem o termo \
pesquisado e a duvida principal; resumo com a base legal do artigo; o paragrafo "{cta}"; \
assinatura conforme a regra acima; ultima linha com 3 a 5 hashtags. Sem link.
{feedback_block}
Nao use ferramentas: responda numa unica mensagem, apenas com o JSON:
{{"tema": "...", "cenas": [{{"destaque": "...", "texto": "..."}}], "final": {{"narracao": "...", "lema": "..."}}, "legenda": "..."}}

ARTIGO -- "{article_title}":
{article_text}

MANUAL DE CONTEUDO DO ESCRITORIO (siga como regra, em especial a secao 4; os exemplos nao sao \
fonte de fatos)
{manual}

{owner_decisions}"""

FEEDBACK_BLOCK = """
VERSAO ANTERIOR (recusada):
{previous}

Reescreva corrigindo: {problems}
"""


def count_words(reel: dict) -> int:
    texts = [scene["texto"] for scene in reel["cenas"]] + [reel["final"]["narracao"]]
    return sum(1 for text in texts for word in text.split() if any(c.isalnum() for c in word))


def _normalize(reel: dict, account: dict) -> dict:
    """Padroniza os campos e garante o fechamento como ultima cena e na legenda."""
    cta = follow_cta(account)
    scenes = [
        {"destaque": expand_ir(" ".join(str(s["destaque"]).split())).upper(),
         "texto": expand_ir(" ".join(str(s["texto"]).split()))}
        for s in reel["cenas"]
    ]
    scenes = [s for s in scenes if not s["texto"].lower().startswith(CTA_START)]
    scenes.append({"destaque": CTA_HIGHLIGHT, "texto": cta})

    final = reel.get("final") or {}
    narration = " ".join(str(final.get("narracao", "")).split())
    if not narration or CTA_START in narration.lower():
        narration = f"Rafael Rocha e Santos Advocacia. {LEMA}."

    caption = ensure_in_caption(str(reel["legenda"]).strip(), cta, cta)
    if account.get("author_oab"):
        signature = (f"{account['author_name']}, {account['author_title']} — {account['author_oab']} — "
                     "Escritório Rafael Rocha e Santos Advocacia")
        caption = ensure_in_caption(caption, account["author_oab"], signature)

    return {
        "tema": expand_ir(str(reel["tema"]).strip()),
        "cenas": scenes,
        "final": {"narracao": expand_ir(narration), "lema": expand_ir(str(final.get("lema") or LEMA).strip())},
        "legenda": expand_ir(caption),
        "voz": "feminina" if account["key"] in FEMALE_VOICE_ACCOUNTS else "masculina",
        "account_key": account["key"],
    }


def validate_reel(reel: dict) -> list[str]:
    problems = []
    words = count_words(reel)
    if words > MAX_WORDS:
        problems.append(f"roteiro longo demais ({words} palavras; maximo {MAX_WORDS}): encurte")
    if not MIN_SCENES <= len(reel["cenas"]) <= MAX_SCENES:
        problems.append(f"{len(reel['cenas'])} cenas (esperado {MIN_SCENES} a {MAX_SCENES})")
    for i, scene in enumerate(reel["cenas"], 1):
        if not 0 < len(scene["destaque"]) <= MAX_HIGHLIGHT_CHARS:
            problems.append(f"cena {i}: destaque vazio ou com mais de {MAX_HIGHLIGHT_CHARS} caracteres")
        if not 0 < len(scene["texto"]) <= MAX_TEXT_CHARS:
            problems.append(f"cena {i}: texto vazio ou com mais de {MAX_TEXT_CHARS} caracteres")
    spoken = " ".join([f"{s['destaque']} {s['texto']}" for s in reel["cenas"]]
                      + [reel["final"]["narracao"], reel["legenda"]]).lower()
    problems += [f'expressao vedada: "{term}"' for term in FORBIDDEN_TERMS if term in spoken]
    return problems


def write_reel(account: dict, post: dict, article_text: str, model: str) -> dict:
    """Gera o roteiro; se violar os limites, pede uma reescrita e, persistindo, levanta ValueError."""
    author_line, signing_instruction = signing_rules(account)
    feedback_block = ""
    for _ in range(2):
        prompt = REEL_PROMPT_TEMPLATE.format(
            page_name=account["page_name"], ig_username=account["ig_username"],
            practice_area=account["practice_area"], author_line=author_line,
            signing_instruction=signing_instruction, max_seconds=MAX_SECONDS, max_words=MAX_WORDS,
            min_scenes=MIN_SCENES, max_scenes=MAX_SCENES, max_highlight=MAX_HIGHLIGHT_CHARS,
            max_text=MAX_TEXT_CHARS, cta=follow_cta(account), lema=LEMA, feedback_block=feedback_block,
            article_title=post["title"], article_text=article_text, manual=load_manual(),
            owner_decisions=OWNER_DECISIONS,
        )
        reel = _normalize(parse_json_reply(_run_claude_code(
            REEL_SYSTEM_PROMPT, prompt, timeout=300, model=model,
            disallowed_tools=",".join(NON_READ_TOOLS + ["Read"]),
        )), account)
        problems = validate_reel(reel)
        if not problems:
            words = count_words(reel)
            return {**reel, "palavras": words, "duracao_estimada_s": round(words / WORDS_PER_SECOND)}
        feedback_block = FEEDBACK_BLOCK.format(
            previous=json.dumps(reel, ensure_ascii=False, indent=2), problems="; ".join(problems)
        )
    raise ValueError("Roteiro do Reels fora das regras apos reescrita: " + "; ".join(problems))


def reel_markdown(reel: dict) -> str:
    scenes = "\n\n".join(
        f"**Cena {i}** — {s['destaque']}: {s['texto']}" for i, s in enumerate(reel["cenas"], 1)
    )
    return f"""### Roteiro do Reels para aprovação
Duração estimada: ~{reel['duracao_estimada_s']} s ({reel['palavras']} palavras) · voz {reel['voz']}

{scenes}

**Final** — {reel['final']['narracao']} (lema: {reel['final']['lema']})

**Legenda do Reels**
```
{reel['legenda']}
```

Depois da sua aprovação, o Claude gera o vídeo localmente e publica."""
