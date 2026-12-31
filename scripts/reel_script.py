"""
Roteiro de Reels sem rosto para o mesmo artigo do carrossel, no formato do gerador de video
local do escritorio (tema, cenas[{destaque,texto,tipo,...}], final{narracao,lema}, legenda), mais
os campos "voz" e "account_key". O video e gerado localmente, depois que Rafael aprova o roteiro.
"""
import json
import math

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
CTA_ICON = "salvar"
FORBIDDEN_TERMS = ("procure um advogado", "contrate", "comente")
LEMA = "Informação para proteger os seus direitos"

# Tipos de cena e campos, na forma que o gerador local (estilo_reels.py) le.
TYPE_FIELDS = {
    "icone": ("icone", "rotulo", "em"),
    "numero": ("numero", "unidade", "rotulo", "em"),
    "checklist": ("titulo", "itens"),
    "comparacao": ("esquerda", "direita"),
    "lei": ("referencia", "trecho", "marcar", "em"),
    "pergunta": ("pergunta", "resposta", "em"),
    "imagem": ("prompt", "pessoa"),
}
ICONS = ("balanca", "documento", "calendario", "dinheiro", "moeda", "casa", "hospital", "empresa",
         "familia", "pessoa", "idoso", "deficiencia", "alerta", "check", "x", "relogio", "carteira",
         "lupa", "celular", "predio", "calculadora", "grafico", "interrogacao", "carta", CTA_ICON)
MAX_NUMBER_CHARS = 6
MIN_ITEMS, MAX_ITEMS = 2, 5
MAX_ITEM_CHARS = 48
MAX_SIDE_CHARS = 70
MAX_EXCERPT_CHARS = 150
MAX_QUESTION_CHARS = 90
MAX_PROMPT_CHARS = 400
MAX_IMAGE_SHARE = 0.6

REEL_SYSTEM_PROMPT = """Voce escreve roteiros de Reels informativos sem rosto para o escritorio \
Rafael Rocha e Santos Advocacia (Juiz de Fora - MG), seguindo as regras de publicidade da OAB \
(Codigo de Etica, Provimento 205/2021). O conteudo e sobrio e informativo, sem promessa, medo, \
preco ou captacao. Responda somente com JSON valido, sem markdown."""

VISUAL_RULES = """VISUAL: toda cena tem um "tipo" e os campos dele, no mesmo objeto da cena. Misture \
cenas de imagem (cerca de 30% a 50% das cenas; no minimo 1 e nunca mais de 60%) com os tipos \
animados, escolhendo o que melhor mostra a frase narrada. "em" (opcional) e uma palavra do "texto" \
da cena, no momento em que o elemento aparece.
- "icone": "icone" (um de: {icons}), "rotulo" (texto curto), "em".
- "numero": "numero" (ate {max_number} caracteres), "unidade" (opcional), "rotulo", "em".
- "checklist": "titulo" (opcional), "itens" ({min_items} a {max_items}, cada um ate {max_item} \
caracteres).
- "comparacao": "esquerda" e "direita", cada uma {{"titulo": "...", "texto": "ate {max_side} \
caracteres"}}.
- "lei": "referencia", "trecho" (ate {max_excerpt} caracteres, fiel ao artigo), "marcar" (parte do \
trecho), "em".
- "pergunta": "pergunta" (ate {max_question} caracteres), "resposta" (opcional), "em".
- "imagem": "prompt" (em INGLES, ate {max_prompt} caracteres) e "pessoa" (true se aparecer qualquer \
pessoa ou parte do corpo, como maos; senao false). Vira uma imagem fotorrealista em estilo \
documental.
Regras de enquadramento dos "prompt" de imagem (obrigatorias):
- UMA cena concreta, tirada da situacao do artigo.
- Enquadramento discreto: maos, perfil, de costas, close de documento, calendario, telefone ou mesa.
- Pessoas hipoteticas e genericas (na historia "Imagine a dona Maria", por exemplo, "a Brazilian \
woman in her sixties"); repita a MESMA descricao da pessoa em todas as cenas em que ela aparece.
- Advogado so de costas ou fora de foco.
- Nunca plano aberto com duas pessoas uma de frente para a outra.
- Sem texto, letras, numeros ou logotipos na imagem.
- Sem dinheiro, vitoria ou comemoracao; sem lagrimas ou drama; sempre respeitoso.""".format(
    icons=", ".join(i for i in ICONS if i != CTA_ICON), max_number=MAX_NUMBER_CHARS,
    min_items=MIN_ITEMS, max_items=MAX_ITEMS, max_item=MAX_ITEM_CHARS, max_side=MAX_SIDE_CHARS,
    max_excerpt=MAX_EXCERPT_CHARS, max_question=MAX_QUESTION_CHARS, max_prompt=MAX_PROMPT_CHARS,
)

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

{visual_rules}

"final.narracao": assinatura curta do escritorio; "final.lema": "{lema}".
"legenda": paragrafos curtos separados por \\n\\n; os primeiros 125 caracteres trazem o termo \
pesquisado e a duvida principal; resumo com a base legal do artigo; o paragrafo "{cta}"; \
assinatura conforme a regra acima; ultima linha com 3 a 5 hashtags. Sem link.
{feedback_block}
Nao use ferramentas: responda numa unica mensagem, apenas com o JSON:
{{"tema": "...", "cenas": [{{"destaque": "...", "texto": "...", "tipo": "imagem", "prompt": "...", \
"pessoa": true}}, {{"destaque": "...", "texto": "...", "tipo": "icone", "icone": "documento", \
"rotulo": "..."}}], "final": {{"narracao": "...", "lema": "..."}}, "legenda": "..."}}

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


def _clean(value):
    """Junta espacos e troca "IR" nos textos que aparecem na tela, inclusive em listas e objetos."""
    if isinstance(value, str):
        return expand_ir(" ".join(value.split()))
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    return value


def _normalize_scene(scene: dict) -> dict:
    tipo = str(scene.get("tipo") or "").strip().lower()
    result = {"destaque": _clean(str(scene["destaque"])).upper(),
              "texto": _clean(str(scene["texto"])), "tipo": tipo}
    for field in TYPE_FIELDS.get(tipo, ()):
        if scene.get(field) is not None:
            result[field] = _clean(scene[field])
    if tipo == "icone" and "icone" in result:
        result["icone"] = str(result["icone"]).lower()
    if tipo == "numero" and "numero" in result:
        result["numero"] = str(result["numero"])
    return result


def _normalize(reel: dict, account: dict) -> dict:
    """Padroniza os campos e garante o fechamento como ultima cena e na legenda."""
    cta = follow_cta(account)
    scenes = [_normalize_scene(s) for s in reel["cenas"]]
    scenes = [s for s in scenes if not s["texto"].lower().startswith(CTA_START)]
    scenes.append({"destaque": CTA_HIGHLIGHT, "texto": cta, "tipo": "icone", "icone": CTA_ICON})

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


def _filled(value, limit: int = 0) -> bool:
    """Texto nao vazio e, se houver limite, dentro dele."""
    return isinstance(value, str) and bool(value.strip()) and (not limit or len(value) <= limit)


def _item_text(item):
    return item.get("texto") if isinstance(item, dict) else item


def _visual_problems(scene: dict) -> list[str]:
    tipo = scene["tipo"]
    if tipo not in TYPE_FIELDS:
        return [f'tipo desconhecido "{tipo}" (use: {", ".join(TYPE_FIELDS)})']
    problems = []
    if tipo == "icone":
        if scene.get("icone") not in ICONS:
            problems.append("icone ausente ou fora da lista")
        if scene["destaque"] != CTA_HIGHLIGHT and not _filled(scene.get("rotulo")):
            problems.append("icone sem rotulo")
    elif tipo == "numero":
        if not _filled(scene.get("numero"), MAX_NUMBER_CHARS):
            problems.append(f"numero vazio ou com mais de {MAX_NUMBER_CHARS} caracteres")
        if not _filled(scene.get("rotulo")):
            problems.append("numero sem rotulo")
    elif tipo == "checklist":
        items = scene.get("itens")
        if not isinstance(items, list) or not MIN_ITEMS <= len(items) <= MAX_ITEMS:
            problems.append(f"checklist precisa de {MIN_ITEMS} a {MAX_ITEMS} itens")
        elif not all(_filled(_item_text(item), MAX_ITEM_CHARS) for item in items):
            problems.append(f"item do checklist vazio ou com mais de {MAX_ITEM_CHARS} caracteres")
    elif tipo == "comparacao":
        for side in ("esquerda", "direita"):
            value = scene.get(side)
            if not isinstance(value, dict) or not _filled(value.get("texto"), MAX_SIDE_CHARS):
                problems.append(f'comparacao: "{side}" precisa de texto de ate {MAX_SIDE_CHARS} caracteres')
    elif tipo == "lei":
        if not _filled(scene.get("referencia")):
            problems.append("lei sem referencia")
        if not _filled(scene.get("trecho"), MAX_EXCERPT_CHARS):
            problems.append(f"lei: trecho vazio ou com mais de {MAX_EXCERPT_CHARS} caracteres")
    elif tipo == "pergunta":
        if not _filled(scene.get("pergunta"), MAX_QUESTION_CHARS):
            problems.append(f"pergunta vazia ou com mais de {MAX_QUESTION_CHARS} caracteres")
    elif tipo == "imagem":
        if not _filled(scene.get("prompt"), MAX_PROMPT_CHARS):
            problems.append(f"imagem: prompt vazio ou com mais de {MAX_PROMPT_CHARS} caracteres")
        if not isinstance(scene.get("pessoa"), bool):
            problems.append('imagem: "pessoa" precisa ser true ou false')
    return problems


def _screen_text(scene: dict) -> str:
    """Textos que aparecem na tela pelo tipo da cena (o prompt da imagem, em ingles, fica de fora)."""
    def walk(value):
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [t for v in value for t in walk(v)]
        if isinstance(value, dict):
            return [t for k, v in value.items() if k != "em" for t in walk(v)]
        return []

    fields = TYPE_FIELDS.get(scene["tipo"], ())
    return " ".join(walk({k: scene[k] for k in fields
                          if k in scene and k not in ("prompt", "icone", "em", "marcar")}))


def validate_reel(reel: dict) -> list[str]:
    problems = []
    words = count_words(reel)
    if words > MAX_WORDS:
        problems.append(f"roteiro longo demais ({words} palavras; maximo {MAX_WORDS}): encurte")
    total = len(reel["cenas"])
    if not MIN_SCENES <= total <= MAX_SCENES:
        problems.append(f"{total} cenas (esperado {MIN_SCENES} a {MAX_SCENES})")
    for i, scene in enumerate(reel["cenas"], 1):
        if not 0 < len(scene["destaque"]) <= MAX_HIGHLIGHT_CHARS:
            problems.append(f"cena {i}: destaque vazio ou com mais de {MAX_HIGHLIGHT_CHARS} caracteres")
        if not 0 < len(scene["texto"]) <= MAX_TEXT_CHARS:
            problems.append(f"cena {i}: texto vazio ou com mais de {MAX_TEXT_CHARS} caracteres")
        problems += [f"cena {i}: {p}" for p in _visual_problems(scene)]
    images = sum(1 for scene in reel["cenas"] if scene["tipo"] == "imagem")
    max_images = math.floor(total * MAX_IMAGE_SHARE)
    if not 1 <= images <= max_images:
        problems.append(f"{images} cenas de imagem em {total} (esperado de 1 a {max_images})")
    spoken = " ".join([f"{s['destaque']} {s['texto']} {_screen_text(s)}" for s in reel["cenas"]]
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
            visual_rules=VISUAL_RULES,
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


def _scene_markdown(number: int, scene: dict) -> str:
    lines = [f"**Cena {number}** — {scene['destaque']}: {scene['texto']}"]
    if scene["tipo"] == "imagem":
        tag = " (pessoa — leva o aviso Imagem ilustrativa)" if scene["pessoa"] else ""
        lines.append(f"🖼️ imagem: {scene['prompt']}{tag}")
    else:
        screen = _screen_text(scene) if scene["tipo"] != "checklist" else " / ".join(
            ([scene["titulo"]] if scene.get("titulo") else [])
            + [_item_text(item) for item in scene["itens"]])
        lines.append(f"tipo: {scene['tipo']}" + (f" — na tela: {screen}" if screen else ""))
    return "  \n".join(lines)


def reel_markdown(reel: dict) -> str:
    scenes = "\n\n".join(_scene_markdown(i, s) for i, s in enumerate(reel["cenas"], 1))
    return f"""### Roteiro do Reels para aprovação
Duração estimada: ~{reel['duracao_estimada_s']} s ({reel['palavras']} palavras) · voz {reel['voz']}

{scenes}

**Final** — {reel['final']['narracao']} (lema: {reel['final']['lema']})

**Legenda do Reels**
```
{reel['legenda']}
```

Depois da sua aprovação, o Claude gera o vídeo localmente e publica."""
