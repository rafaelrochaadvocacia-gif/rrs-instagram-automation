"""
Roteiro de Reels sem rosto para o mesmo artigo do carrossel, no formato do gerador de video
local do escritorio (tema, cenas[{funcao,destaque,texto,tipo,...}], final{narracao,lema}, legenda),
mais os campos "voz" e "account_key". O nivel minimo e o roteiro do padrao-ouro do Rafael (secao 9
do manual): cada cena com uma funcao (GANCHO, revelacoes, ALERTA E ORIENTACAO, CHAMADA PARA ACAO). O video e gerado localmente, depois que Rafael aprova o roteiro.
"""
import json
import math

from generate_content import (CAPTION_SAVE_SHARE_CTA, OWNER_DECISIONS, _run_claude_code,
                              caption_follow_cta, caption_signature, ensure_in_caption, expand_ir,
                              load_manual, load_prompt_mestre, parse_json_reply, signing_rules)
from review_carousel import NON_READ_TOOLS

WORDS_PER_SECOND = 2.3
TARGET_SECONDS = "45 a 50"
TARGET_WORDS = "110 a 130"
MAX_SECONDS = 60
MIN_WORDS, MAX_WORDS = 85, 135
MIN_SCENES, MAX_SCENES = 4, 9
MAX_HIGHLIGHT_CHARS = 22
MAX_TEXT_CHARS = 160
FEMALE_VOICE_ACCOUNTS = {"previdenciaria", "familia"}
CTA_MARK = "salve e compartilhe"
CTA_FALLBACK = "Salve e compartilhe este vídeo com quem precisa dessa informação!"
CTA_HIGHLIGHT = "SALVE E COMPARTILHE!"
CTA_ICON = "salvar"
# Funcao narrativa de cada cena (padrao-ouro do Rafael). A primeira e o gancho e a ultima, o CTA.
HOOK_FUNCTION = "GANCHO"
CTA_FUNCTION = "CHAMADA PARA AÇÃO"
SCENE_FUNCTIONS = (HOOK_FUNCTION, "PRIMEIRA REVELAÇÃO", "QUEBRA DE EXPECTATIVA", "SEGUNDA REVELAÇÃO",
                   "TERCEIRA REVELAÇÃO", "ALERTA E ORIENTAÇÃO", CTA_FUNCTION)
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

NIVEL EXIGIDO: no MINIMO o nivel do roteiro de Reels do PADRAO-OURO escrito pelo Rafael (secao 9 \
do manual, abaixo): mais rapido que o carrossel, gancho forte, revelacoes surpreendentes e \
conclusao que incentiva o compartilhamento. Imite estrutura, tom e ritmo; os fatos vem so do \
artigo.

DURACAO: {target_seconds} s, ou seja, cerca de {target_words} palavras somando todos os \
"cenas[].texto" e "final.narracao" (minimo {min_words}, maximo {max_words} palavras = \
{max_seconds} s).

CENAS: de {min_scenes} a {max_scenes} cenas, cada uma com "funcao", na ordem: "GANCHO" (0 a 5 s) \
-> "PRIMEIRA REVELAÇÃO" -> "QUEBRA DE EXPECTATIVA" -> "SEGUNDA REVELAÇÃO" (opcional: "TERCEIRA \
REVELAÇÃO") -> "ALERTA E ORIENTAÇÃO" -> "CHAMADA PARA AÇÃO" (a ultima). A assinatura do \
escritorio e o card final automatico ("final"), nao uma cena.
- GANCHO: nos 3 primeiros segundos, a pergunta que o publico pesquisa sobre o TEMA PRINCIPAL + \
"Cuidado: ..." (ex.: "Previdência privada entra na partilha do divórcio? Cuidado: nem todo plano \
recebe o mesmo tratamento!").
- Revelacoes: uma regra por cena, em linguagem simples; a quebra de expectativa comeca com \
"Mas..."; a segunda revelacao com "E tem mais: ...".
- ALERTA E ORIENTAÇÃO: "Por isso, antes de ..., confira ..." com 2 a 4 pontos.
- CHAMADA PARA AÇÃO: "texto" exatamente no formato "Está passando por <situacao do tema> ou \
conhece alguém nessa situação? Salve e compartilhe este vídeo!".
"texto" (narracao, ate {max_text} caracteres): tom de conversa, como quem explica a um amigo, sem \
parecer leitura de texto juridico; conectores ("Mas", "E tem mais:", "Por isso", "Cuidado:"); \
exclamacoes com moderacao (gancho, surpresa e CTA); modalidade cautelosa ("em regra", "podem"); \
SEM numero de artigo de lei, REsp ou sumula.
"destaque" (texto na tela): frase curta e forte em CAIXA ALTA, ate {max_highlight} caracteres, \
com o termo-chave da cena ("PGBL E VGBL", "FUNDO DE PENSÃO FECHADO" fica longo: prefira "FUNDO \
DE PENSÃO", "FGTS NÃO SACADO", "ANTES DE ASSINAR"). A linha de apoio curta ("Podem entrar na \
partilha.", "Em regra, fica de fora.") vai no campo do tipo visual ("rotulo", "resposta", \
"titulo" etc.).
NAO PODE: "procure um advogado", "contrate", "comente", voz que se apresente como advogado ou \
cliente. Pode usar personagem hipotetico, sem rotulo "ficticio", nunca caso real e nunca com \
desfecho vitorioso.

ESCREVA PARA O OUVIDO (Prompt Mestre 2.8): frases curtas, palavras faceis de pronunciar; "destaque" \
e textos na tela reforcam a narracao, sem repetir a frase falada.
COMPLEMENTAR AO CARROSSEL (Prompt Mestre 4.4): o Reels apresenta a ideia central de forma rapida; o \
carrossel aprofunda. Nao copie os textos dele.
{carousel_block}PRECISAO (2.10): nao invente leis nem julgados; diferencie regra geral, excecao e \
entendimento; nunca garanta resultado. A legenda complementa (2.9), sem so repetir a narracao.

{visual_rules}

"final.narracao": assinatura curta e breve do escritorio (ex.: "Rafael Rocha e Santos \
Advocacia."); "final.lema": "{lema}".
"legenda": mesma estrutura da legenda do carrossel no padrao-ouro (manual 3.7), em paragrafos \
curtos separados por \\n\\n: pergunta + resposta-teaser com "!" (termo pesquisado nos primeiros \
125 caracteres); "Muitas pessoas não sabem, mas ..."; linha de contexto com dois-pontos; lista \
de 3 a 5 regras, uma por linha, comecando com "• "; por que importa ("Por isso, ..."); "Um \
detalhe que passa despercebido hoje ..."; pergunta empatica ("Está passando por ...?"); \
exatamente "{caption_save_share}"; exatamente "{caption_cta}"; assinatura em 3 linhas conforme a \
regra acima; ultima linha com 3 a 5 hashtags. Sem link, sem numero de lei, sem "📌".
{feedback_block}
Nao use ferramentas: responda numa unica mensagem, apenas com o JSON:
{{"tema": "...", "cenas": [{{"funcao": "GANCHO", "destaque": "...", "texto": "...", "tipo": "imagem", \
"prompt": "...", "pessoa": true}}, {{"funcao": "PRIMEIRA REVELAÇÃO", "destaque": "...", "texto": \
"...", "tipo": "icone", "icone": "documento", "rotulo": "..."}}], "final": {{"narracao": "...", \
"lema": "..."}}, "legenda": "..."}}

ARTIGO -- "{article_title}":
{article_text}

PROMPT MESTRE (CAMADA BASE)
{prompt_mestre}

MANUAL DE CONTEUDO DO ESCRITORIO (siga como regra, em especial a secao 4 e o padrao-ouro da \
secao 9; os exemplos nao sao fonte de fatos)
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
    result = {"funcao": _clean(str(scene.get("funcao") or "")).upper(),
              "destaque": _clean(str(scene["destaque"])).upper(),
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
    """Padroniza os campos e garante a chamada para acao como ultima cena e o fechamento na legenda."""
    handle = f"@{account['ig_username']}"
    scenes = [_normalize_scene(s) for s in reel["cenas"]]
    # So a ultima cena pode ser o CTA; um CTA no meio do roteiro sai.
    scenes = [s for s in scenes[:-1] if CTA_MARK not in s["texto"].lower()] + scenes[-1:]
    cta_text = CTA_FALLBACK
    if scenes and (CTA_MARK in scenes[-1]["texto"].lower() or scenes[-1]["funcao"] == CTA_FUNCTION):
        cta_text = scenes.pop()["texto"]
        if CTA_MARK not in cta_text.lower():
            cta_text = f"{cta_text.rstrip()} Salve e compartilhe este vídeo!"
    scenes.append({"funcao": CTA_FUNCTION, "destaque": CTA_HIGHLIGHT, "texto": cta_text,
                   "tipo": "icone", "icone": CTA_ICON, "rotulo": handle})
    if scenes and not scenes[0]["funcao"]:
        scenes[0]["funcao"] = HOOK_FUNCTION

    final = reel.get("final") or {}
    narration = " ".join(str(final.get("narracao", "")).split())
    if not narration or CTA_MARK in narration.lower():
        narration = "Rafael Rocha e Santos Advocacia."

    caption = ensure_in_caption(str(reel["legenda"]).strip(), f"Siga {handle}", caption_follow_cta(account))
    if account.get("author_oab"):
        caption = ensure_in_caption(caption, account["author_oab"], caption_signature(account))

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
    elif words < MIN_WORDS:
        problems.append(f"roteiro curto e seco demais ({words} palavras; alvo {TARGET_WORDS}): "
                        "desenvolva as revelacoes em tom de conversa")
    total = len(reel["cenas"])
    if not MIN_SCENES <= total <= MAX_SCENES:
        problems.append(f"{total} cenas (esperado {MIN_SCENES} a {MAX_SCENES})")
    if reel["cenas"] and reel["cenas"][0]["funcao"] != HOOK_FUNCTION:
        problems.append(f'a primeira cena precisa ter funcao "{HOOK_FUNCTION}"')
    for i, scene in enumerate(reel["cenas"], 1):
        if scene["funcao"] not in SCENE_FUNCTIONS:
            problems.append(f'cena {i}: funcao "{scene["funcao"]}" invalida (use: {", ".join(SCENE_FUNCTIONS)})')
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


def _carousel_block(carousel: dict | None) -> str:
    """Titulos do carrossel do mesmo artigo, para o Reels complementar em vez de copiar."""
    if not carousel:
        return ""
    titles = " | ".join(s["headline"] for s in carousel["slides"][1:] if s.get("headline"))
    return f"Titulos do carrossel (referencia do que ele ja aprofunda): {titles}\n"


def write_reel(account: dict, post: dict, article_text: str, model: str,
               carousel: dict | None = None) -> dict:
    """Gera o roteiro; se violar os limites, pede uma reescrita e, persistindo, levanta ValueError."""
    author_line, signing_instruction = signing_rules(account)
    feedback_block = ""
    for _ in range(2):
        prompt = REEL_PROMPT_TEMPLATE.format(
            page_name=account["page_name"], ig_username=account["ig_username"],
            practice_area=account["practice_area"], author_line=author_line,
            signing_instruction=signing_instruction, max_seconds=MAX_SECONDS, max_words=MAX_WORDS,
            min_words=MIN_WORDS, target_seconds=TARGET_SECONDS, target_words=TARGET_WORDS,
            min_scenes=MIN_SCENES, max_scenes=MAX_SCENES, max_highlight=MAX_HIGHLIGHT_CHARS,
            max_text=MAX_TEXT_CHARS, caption_save_share=CAPTION_SAVE_SHARE_CTA,
            caption_cta=caption_follow_cta(account), lema=LEMA, feedback_block=feedback_block,
            visual_rules=VISUAL_RULES,
            article_title=post["title"], article_text=article_text, manual=load_manual(),
            owner_decisions=OWNER_DECISIONS, prompt_mestre=load_prompt_mestre(),
            carousel_block=_carousel_block(carousel),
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
    funcao = f" ({scene['funcao']})" if scene.get("funcao") else ""
    lines = [f"**Cena {number}{funcao}** — {scene['destaque']}: {scene['texto']}"]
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
