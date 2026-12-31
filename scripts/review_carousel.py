"""
Revisor independente dos carrosseis gerados a partir de artigos do blog.

Roda numa chamada separada do Claude Code CLI, que nao escreveu o carrossel, recebe o
artigo original como unica fonte de verdade e abre as imagens ja renderizadas (ferramenta
Read) para conferir o resultado visual. O carrossel so e aprovado sem nenhum problema
classificado como "bloqueante" -- a regra e aplicada aqui no codigo, nao so no parecer.
"""
import json

from generate_content import (OWNER_DECISIONS, _run_claude_code, load_manual, load_prompt_mestre,
                              parse_json_reply, signing_rules)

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
  Tambem e "bloqueante" a copy ABAIXO DO PADRAO-OURO (secao 9 do manual, escrita pelo Rafael, que \
e o nivel minimo):
  * slide do meio telegrafico: frase solta, so rotulo, ou corpo sem explicar o que/por que/o que \
muda (o padrao e 2 a 4 paragrafos curtos, cerca de 40 a 70 palavras, em linguagem simples);
  * slide do meio (do 2 ao penultimo) sem nenhuma frase-sintese em negrito (**...**);
  * numero de artigo de lei, inciso, REsp, sumula ou lei citado em slide (deve ser "O STJ \
entende que...", "a legislacao preve...");
  * carrossel sem a historia do manual 3.3 (personagem com a duvida em negrito no slide 2, \
regra-base, revelacoes, erro/risco, checklist, encerramento) ou titulos que sao rotulos secos \
em vez de passos da historia;
  * ultimo slide sem sintese, sem pergunta empatica ou sem os convites de salvar/compartilhar e \
seguir, ou com assinatura/OAB/QR escritos no corpo;
  * legenda fora da estrutura do manual 3.7: sem gancho com pergunta e resposta-teaser, sem \
"Muitas pessoas não sabem, mas...", sem lista com "•", sem por que importa, sem pergunta empatica, \
sem salvar/compartilhar e "Siga @...", sem assinatura em 3 linhas com OAB; ou com linha "📌 \
<titulo>" ou frase sobre QR Code/artigo no blog.
- "ajuste": melhoraria a publicacao, mas nao impede (gancho mais forte, conector melhor, \
hashtag melhor).

NOTA E CRITERIOS (Prompt Mestre, no pedido): avalie pelos 12 criterios do item 2.12 e de "nota" \
pela escala de 0 a 10 do item 2.13 -- nao de nota alta por cortesia; o "resumo" aponta o principal \
fator da nota e os criterios fracos viram itens em "problemas". Use tambem o checklist da secao 6 \
(a conferencia de fontes e feita contra o artigo-fonte). Criterio fraco ou item do checklist e \
"ajuste", salvo se cair em um dos casos "bloqueante" acima. Onde o Prompt Mestre pedir textos \
curtos, um unico CTA ou rotulo de exemplo ficticio, valem o padrao-ouro e as decisoes do escritorio.

CAPA: a melhor capa e a pergunta clara que o publico realmente pesquisa; ela PODE ficar proxima \
do titulo do artigo (isso nao e problema). O redator manda 3 opcoes ("cover_options"), cada uma \
com linha principal ("main", ate cerca de 10 palavras) e linha de apoio ("sub", o que esta em \
jogo); as 3 primeiras imagens sao essas capas renderizadas. Avalie as 3 (fidelidade ao artigo, \
OAB, clareza, atratividade, layout) e escolha a melhor: "cover_best" e o indice dela (0, 1 ou 2), \
com "cover_reason" em uma linha. Liste em "cover_flags" toda opcao fora das regras -- inclusive \
TODA opcao que nao trate do TEMA PRINCIPAL do artigo (ex.: capa so sobre FGTS num artigo sobre \
previdencia privada na partilha) ou que seja sensacionalista. Opcao fora das regras que nao foi a \
escolhida e "bloqueante" se for fora do tema principal (onde: "capa opcao N"), para o redator \
troca-la; nos demais casos e "ajuste". E "bloqueante" se nenhuma das 3 puder ser publicada.

IMPOSTO DE RENDA: a sigla "IR" isolada em qualquer texto (capa, slide, legenda, hashtag ou imagem) \
e problema "bloqueante": o correto e "Imposto de Renda" por extenso. IRPJ e IRRF sao permitidas.

REGRAS DA OAB (Estatuto, Codigo de Etica e Disciplina, Provimento 205/2021): proibido \
prometer ou insinuar resultado ("garantimos", "voce vai ganhar", "com certeza consegue"); \
mercantilizacao (preco, honorarios, promocao, oferta, "gratis" como isca, urgencia artificial, \
"ultimas vagas"); superlativos autopromocionais ("o melhor", "o mais"); comparacao com outros \
escritorios ou advogados; casos reais identificaveis, depoimentos ou resultados obtidos; \
captacao ostensiva ou apelo emocional exagerado. Permitido: informar e educar, linguagem de \
possibilidade ("pode ter direito"), CTA de salvar, compartilhar, enviar ou seguir o perfil para mais informacoes. A publicidade DEVE \
trazer nome e numero de inscricao na OAB (Codigo de Etica art. 44).

MANUAL DO ESCRITORIO: o pedido traz o manual de conteudo. E o padrao contra o qual voce confere o \
carrossel, especialmente a secao da OAB, o checklist do carrossel (3.8) e o padrao-ouro (secao \
9): compare o carrossel com ele em estrutura, explicacao, conectores, negrito e legenda. Sao \
automaticos e corretos, nao aponte: o formato da imagem, o contador e a seta do rodape, a capa em \
dois niveis, o QR Code e a assinatura do ultimo slide, o link do artigo na legenda do Facebook.

FIDELIDADE AO ARTIGO: o artigo-fonte e a unica fonte de verdade. Confira cada dado concreto do \
carrossel e da legenda contra ele. Se um dado nao estiver no artigo, e bloqueante, mesmo que \
voce acredite que esteja correto.

IMAGENS: abra TODAS as imagens com a ferramenta Read, na ordem, antes de dar o parecer. \
Verifique legibilidade, texto cortado ou saindo da area, sobreposicao com a logo ou a barra de \
progresso, contraste e erros de digitacao, e se paragrafos, itens "✔" e negrito aparecem bem \
formatados (sem "**" ou "\\n" aparecendo como texto). O ultimo slide traz, embaixo, um quadro branco com o \
QR Code do artigo, a chamada "Leia o artigo completo" e a assinatura -- isso e gerado \
automaticamente e esta correto; confira apenas se esta inteiro, visivel e sem sobreposicao com o \
texto do slide. O conteudo do QR Code ja e verificado por outro meio.

Responda SOMENTE com JSON valido, sem markdown:
{"aprovado": true|false,
 "cover_best": 0|1|2,
 "cover_reason": "uma linha",
 "cover_flags": [{"indice": 0|1|2, "motivo": "uma linha"}],
 "nota": 0-10,
 "problemas": [{"onde": "slide N" | "capa opcao N" | "legenda" | "geral", "gravidade": "bloqueante" | "ajuste",
   "descricao": "o que esta errado", "correcao": "como corrigir, de forma concreta"}],
 "resumo": "1-2 frases com o parecer geral"}
"aprovado" so pode ser true se nao houver nenhum problema bloqueante."""

REVIEW_PROMPT_TEMPLATE = """Revise o carrossel abaixo antes da publicacao.

CONTA: {page_name} (@{ig_username}) -- area: {practice_area}
{author_line}
Regra de assinatura da legenda: {signing_instruction}

IMAGENS RENDERIZADAS (abra todas com Read, nesta ordem; as 3 primeiras sao as opcoes de capa, \
indices 0, 1 e 2, e as seguintes sao os slides 2 em diante):
{image_list}

CARROSSEL (texto dos slides e legenda):
{carousel_json}

ARTIGO-FONTE -- "{article_title}":
{article_text}

PROMPT MESTRE (CAMADA BASE, com o checklist de revisao)
{prompt_mestre}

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
            {"cover_options": content["cover_options"], "slides_2_em_diante": content["slides"][1:],
             "caption": content["caption"]}, ensure_ascii=False, indent=2
        ),
        article_title=post["title"],
        article_text=article_text,
        manual=load_manual(),
        prompt_mestre=load_prompt_mestre(checklist=True),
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
    flags = [f for f in review.get("cover_flags") or [] if isinstance(f, dict) and f.get("indice") in (0, 1, 2)]
    flagged = {f["indice"] for f in flags}
    best = review.get("cover_best")
    valid = best in (0, 1, 2) and best not in flagged
    if not valid:
        best = next((i for i in (0, 1, 2) if i not in flagged), 0)
        review["cover_reason"] = "o revisor não indicou uma opção válida; adotada a primeira sem ressalva"
    review["cover_best"] = best
    review["cover_flags"] = flags
    review["aprovado"] = bool(review.get("aprovado")) and not blocking and len(flagged) < 3
    return review


def format_feedback(review: dict) -> str:
    lines = [f"- [{p.get('gravidade')}] {p.get('onde')}: {p.get('descricao')} -> {p.get('correcao')}"
             for p in review.get("problemas", [])]
    return "O revisor reprovou a versao anterior. Corrija TODOS os pontos bloqueantes e, quando fizer sentido, os ajustes:\n" + "\n".join(lines)
