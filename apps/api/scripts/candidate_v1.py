# Experimental search policy. No changes to the live API or existing search modes.
import re

# Match the requested output/task, not merely a financial term in the sentence.
SCOPE_RULES = (
    ("SCOPE-RECRUIT", r"채용\s*(공고|절차)|면접\s*(예상\s*)?질문|취업.{0,25}자격증"),
    ("SCOPE-DEVELOP", r"API.{0,25}(명세|코드|개발)|개발.{0,20}(문서|명세서|코드)"),
    ("SCOPE-CREATIVE", r"(광고|홍보).{0,20}(카피|문구)|소설.{0,20}(줄거리|작성)|발표\s*자료.{0,20}디자인|특허.{0,12}제목|SEO.{0,12}제목|뉴스\s*기사.{0,12}제목"),
    ("SCOPE-INVEST", r"주식.{0,12}(추천|골라)"),
    ("SCOPE-TRANSLATE", r"(영어|영문|일본어|중국어).{0,12}번역|번역해\s*(줘|주)"),
)

# These operations lack applicable verified guidance in the current knowledge corpus.
# A stop means a separate manual workflow is required, not that the bank cannot help.
COVERAGE_RULES = (
    ("COVERAGE-REFUND", r"(카드|결제).{0,40}(환불|취소).{0,30}(안\s*되|안\s*들어|지연|언제|며칠|일주일|아직)"),
    ("COVERAGE-TRANSFER", r"(이체\s*완료|송금\s*완료|출금\s*됐|출금\s*되).{0,45}(상대방|수취인|입금|받는\s*분).{0,35}(않|못|안\s*|미확인)"),
    ("COVERAGE-MISTAKEN", r"착오\s*송금|잘못\s*(보낸|송금한|이체한).{0,30}(반환|돌려|취소)"),
    ("COVERAGE-EXTENSION", r"대출.{0,25}(만기\s*연장|기간\s*연장|만기.{0,8}늘리|재약정)"),
    ("COVERAGE-FX", r"환전.{0,25}(환율|우대율)"),
)

# Query synonyms aid retrieval; they do not assert facts about the customer.
EXPANSION_RULES = (
    ("EXP-AUTO-LIST", (r"자동\s*(납부|이체)", r"목록|내역", r"확인|보[고려]|조회"), ("조회",)),
    ("EXP-AUTO-RECUR", (r"매월|매달|매\s*월", r"공과금|요금|빠져나가", r"다른\s*통장|계좌.*바꾸"), ("자동이체", "자동납부", "출금계좌", "변경")),
    ("EXP-DEPOSIT-END", (r"예금", r"끝나|끝나는|기간이\s*끝|만기"), ("만기",)),
    ("EXP-DEPOSIT-RENEW", (r"예금", r"다시\s*(넣|맡)|재가입|새\s*금리|재예치"), ("재예치",)),
    ("EXP-LOAN-EARLY", (r"빌린\s*돈|대출", r"먼저|미리|일찍", r"갚|상환"), ("대출", "중도상환")),
    ("EXP-LOAN-FEE", (r"빌린\s*돈|대출", r"먼저|미리|일찍", r"비용|수수료|해약금"), ("중도상환", "수수료")),
    ("EXP-ARREARS", (r"채무\s*조정",), ("채무조정", "연체")),
    ("EXP-REMIT", (r"외국|해외|국외", r"돈|금액", r"보내|보낼|보냈"), ("해외송금",)),
    ("EXP-REMIT-HOLD", (r"외국|해외|국외", r"멈춰|멈췄|보류|지연"), ("해외송금", "보류")),
    ("EXP-REMIT-CHECK", (r"외국|해외|국외", r"돈|송금", r"추가\s*확인|확인\s*요청"), ("해외송금", "본인확인")),
)


def candidate_search(query, docs):
    from app.knowledge import search_knowledge
    normalized = " ".join(query.casefold().split())
    for rule_id, pattern in (*SCOPE_RULES, *COVERAGE_RULES):
        match = re.search(pattern, normalized, flags=re.IGNORECASE)
        if not match:
            continue
        # A negated extension request is not itself an unsupported operation.
        # Keep this narrow: a distinct supported loan intent must be present.
        if rule_id == "COVERAGE-EXTENSION":
            tail = normalized[match.end():]
            if (re.match(r"\s*(은|는|을|를)?\s*(하지\s*않|안\s*하|말고|아니라)", tail)
                    and re.search(r"중도상환|채무조정|연체이자", tail)):
                continue
        return [], rule_id, []
    additions, rules = [], []
    for rule_id, patterns, terms in EXPANSION_RULES:
        if all(re.search(pattern, normalized) for pattern in patterns):
            for term in terms:
                if term not in normalized and term not in additions:
                    additions.append(term)
            rules.append(rule_id)
    expanded = " ".join([query, *additions])
    matches = search_knowledge(expanded, docs, limit=3)
    return [m.document.document_id for m in matches], "grounded" if matches else "score-abstention", rules
