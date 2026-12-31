"""
Revisor independente dos carrosseis gerados a partir de artigos do blog.

Roda numa chamada separada do Claude Code CLI, que nao escreveu o carrossel, recebe o
artigo original como unica fonte de verdade e abre as imagens ja renderizadas (ferramenta
Read) para conferir o resultado visual. O carrossel so e aprovado sem nenhum problema
classificado como "bloqueante" -- a regra e aplicada aqui no codigo, nao so no parecer.
"""
import json

from generate_content import (OWNER_DECISIONS, _run_claude_code, load_manual, parse_json_reply,
                              signing_rules)

NON_READ_TOOLS = ["Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "Glob", "Grep",
                  "WebFetch", "WebSearch", "Task", "TodoWrite"]

REVIEW_SYSTEM_PROMPT = """Voce e o revisor final das publicacoes de Instagram e Facebook do \
escritorio Rafael Rocha e Santos Advocacia (Juiz de Fora - MG). Nada e publicado sem a sua \
aprovacao, e o que voce aprovar vai ao ar com o nome do escritorio e dos advogados. Voce nao \
escreveu o carrossel: revise com olhar critico, como um socio cuidadoso revisaria o trabalho \
de um estagiario talentoso. Seja rigoroso no que importa e nao invente problemas cosmeticos.

Classifique cada problema como:
- "bloqueante": impede a publicacao. Use para: violacao das regras de publicidade da OAB; \
afirmacao juridica (lei, artigo, sumula, prazo, valor, percentual, data, requisito, documento) \
que nao esteja no artigo-fonte ou que o contradiga; requisito apresentado como obrigatorio \
quando o artigo usa linguagem de possibilidade; assinatura com autor ou titulo errado; numero \
da OAB ausente ou errado na legenda (quando a conta tem autor) ou na assinatura do ultimo slide; \
alguem chamado de especialista em area diferente do titulo configurado; violacao de regra DEVE ou \
NAO PODE do manual de conteudo; texto cortado, sobreposto ou ilegivel nas imagens; letras separadas ou \
espacamento irregular dentro de palavras nas imagens (ex.: "f amilia", "def iciencia"), mesmo \
que o texto continue legivel; erro de portugues visivel; slide fora de ordem ou sem sentido; QR Code ausente, cortado ou encoberto no ultimo \
slide; legenda com link ou endereco de site (o artigo e indicado so pelo QR Code).
- "ajuste": melhoraria a publicacao, mas nao impede (gancho mais forte, frase mais curta, \
hashtag melhor).

CAPA: o headline do slide 1 e o proprio titulo do artigo, escolhido pelo escritorio. Nao aponte \
o tamanho nem a redacao dele como problema; continue apontando se ele estiver cortado ou ilegivel \
na imagem.

REGRAS DA OAB (Estatuto, Codigo de Etica e Disciplina, Provimento 205/2021): proibido \
prometer ou insinuar resultado ("garantimos", "voce vai ganhar", "com certeza consegue"); \
mercantilizacao (preco, honorarios, promocao, oferta, "gratis" como isca, urgencia artificial, \
"ultimas vagas"); superlativos autopromocionais ("o melhor", "o mais"); comparacao com outros \
escritorios ou advogados; casos reais identificaveis, depoimentos ou resultados obtidos; \
captacao ostensiva ou apelo emocional exagerado. Permitido: informar e educar, linguagem de \
possibilidade ("pode ter direito"), CTA de salvar, enviar, ler o artigo ou seguir o perfil para mais informacoes. A publicidade DEVE \
trazer nome e numero de inscricao na OAB (Codigo de Etica art. 44).

MANUAL DO ESCRITORIO: o pedido traz o manual de conteudo. E o padrao contra o qual voce confere o \
carrossel, especialmente a secao da OAB e o checklist do carrossel. Sao automaticos e corretos, \
nao aponte: o formato da imagem, o contador e a seta do rodape e a capa em dois niveis.

FIDELIDADE AO ARTIGO: o artigo-fonte e a unica fonte de verdade. Confira cada dado concreto do \
carrossel e da legenda contra ele. Se um dado nao estiver no artigo, e bloqueante, mesmo que \
voce acredite que esteja correto.

IMAGENS: abra TODAS as imagens com a ferramenta Read, na ordem, antes de dar o parecer. \
Verifique legibilidade, texto cortado ou saindo da area, sobreposicao com a logo ou a barra de \
progresso, contraste e erros de digitacao. O ultimo slide traz, embaixo, um quadro branco com o \
QR Code do artigo, a chamada "Leia o artigo completo" e a assinatura -- isso e gerado \
automaticamente e esta correto; confira apenas se esta inteiro, visivel e sem sobreposicao com o \
texto do slide. O conteudo do QR Code ja e verificado por outro meio.

Responda SOMENTE com JSON valido, sem markdown:
{"aprovado": true|false,
 "nota": 0-10,
 "problemas": [{"onde": "slide N" | "legenda" | "geral", "gravidade": "bloqueante" | "ajuste",
   "descricao": "o que esta errado", "correcao": "como corrigir, de forma concreta"}],
 "resumo": "1-2 frases com o parecer geral"}
"aprovado" so pode ser true se nao houver nenhum problema bloqueante."""

REVIEW_PROMPT_TEMPLATE = """Revise o carrossel abaixo antes da publicacao.

CONTA: {page_name} (@{ig_username}) -- area: {practice_area}
{author_line}
Regra de assinatura da legenda: {signing_instruction}

IMAGENS RENDERIZADAS (abra todas com Read, nesta ordem):
{image_list}

CARROSSEL (texto dos slides e legenda):
{carousel_json}

ARTIGO-FONTE -- "{article_title}":
{article_text}

MANUAL DE CONTEUDO DO ESCRITORIO (padrao de revisao; os exemplos dele nao sao fonte de fatos)
{manual}

{owner_decisions}"""


def review_carousel(account: dict, post: dict, article_text: str, content: dict,
                    image_paths: list[str], model: str) -> dict:
    author_line, signing_instruction = signing_rules(account)
    prompt = REVIEW_PROMPT_TEMPLATE.format(
        page_name=account["page_name"],
        ig_username=account["ig_username"],
        practice_area=account["practice_area"],
        author_line=author_line,
        signing_instruction=signing_instruction,
        image_list="\n".join(f"{i}. {p}" for i, p in enumerate(image_paths, 1)),
        carousel_json=json.dumps(
            {"slides": content["slides"], "caption": content["caption"]}, ensure_ascii=False, indent=2
        ),
        article_title=post["title"],
        article_text=article_text,
        manual=load_manual(),
        owner_decisions=OWNER_DECISIONS,
    )
    raw = _run_claude_code(
        REVIEW_SYSTEM_PROMPT,
        prompt,
        allowed_tools="Read",
        max_turns=len(image_paths) + 6,
        timeout=600,
        model=model,
        disallowed_tools=",".join(NON_READ_TOOLS),
    )
    review = parse_json_reply(raw)
    problems = review.get("problemas") or []
    blocking = [p for p in problems if p.get("gravidade") == "bloqueante"]
    review["problemas"] = problems
    review["aprovado"] = bool(review.get("aprovado")) and not blocking
    return review


def format_feedback(review: dict) -> str:
    lines = [f"- [{p.get('gravidade')}] {p.get('onde')}: {p.get('descricao')} -> {p.get('correcao')}"
             for p in review.get("problemas", [])]
    return "O revisor reprovou a versao anterior. Corrija TODOS os pontos bloqueantes e, quando fizer sentido, os ajustes:\n" + "\n".join(lines)
