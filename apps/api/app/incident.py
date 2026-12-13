"""Question-only incident triage, independent of evidence and model output."""

import re
from dataclasses import dataclass
from enum import StrEnum

FRAUD_SIGNALS = ("보이스피싱", "스미싱", "사기피해", "명의도용", "의심거래", "지급정지")


class Urgency(StrEnum):
    NONE = "none"
    INFORMATION = "information"
    REVIEW = "review"
    URGENT = "urgent"


@dataclass(frozen=True)
class Incident:
    urgency: Urgency
    reason: str


# Alternatives within each group, conjunction between groups.
SIGNALS = {
    "fraud": (FRAUD_SIGNALS,),
    "exposure": (
        (
            "개인정보",
            "인증정보",
            "비밀번호",
            "인증번호",
            "otp",
            "신분증",
            "주민번호",
            "계좌번호",
        ),
        (
            "노출",
            "유출",
            "넘겼",
            "보냈",
            "알려주지",
            "전달했",
            "알려줬",
            "알려주었",
            "공유했",
            "입력했",
            "요구",
            "탈취",
            "누설",
        ),
    ),
    "unauthorized": (
        ("거래", "결제", "출금", "송금", "이체", "승인", "대출", "개통"),
        (
            "미승인",
            "무단",
            "하지않은",
            "한적없",
            "산적없",
            "모르는",
            "몰래",
            "동의없이",
            "안했",
            "기억없는",
        ),
    ),
    "card": (("카드", "결제"), ("분실", "도난", "부정사용", "잃어버")),
}
GENERAL = (
    "예방",
    "교육",
    "가상",
    "예시",
    "인용",
    "번역",
    "소설",
    "문구",
    "뜻",
    "만약",
    "경우",
    "한다면",
    "하면",
    "했을때",
    "접수됐",
    "접수여부",
    "접수확인",
)
ACTUAL = (
    "당했",
    "의심",
    "발생했",
    "됐어요",
    "되었습니다",
    "됐습니다",
    "했어요",
    "했습니다",
    "보냈",
    "알려줬",
    "넘겼",
    "잃어버렸",
    "빠져",
    "피해를",
    "신고하려",
    "신고해",
    "분실했",
    "도난당",
    "신고하고",
    "도와",
    "왔어요",
)
DENIAL = re.compile(
    r"(?:피해)?(?:은|는|이|가)?(?:아니|아닙|아닌|없)|(?:하지|되지|되지는|하지는|주지)않|않|없습니다|없어요"
)
QUOTES = re.compile(r"""“[^”]*”|‘[^’]*’|"[^"]*"|'[^']*'|「[^」]*」""")


def classify(question: str) -> Incident:
    text = "".join(question.casefold().split())
    quoted = QUOTES.sub("", text)
    best = Incident(Urgency.NONE, "no-signal")
    if quoted != text and any(
        word in text for word in ("인용", "번역", "문구", "예시", "교육")
    ):
        text = quoted
        best = Incident(Urgency.INFORMATION, "quoted")
    for clause in re.split(
        r"[.!?。,]|지만|그런데",
        text.replace("아니고", "아니.").replace("아니지만", "아니."),
    ):
        for reason, groups in SIGNALS.items():
            if not all(any(word in clause for word in group) for group in groups):
                continue
            # A denial must concern the incident, not lack of consent.
            last = max(
                clause.rfind(word) + len(word)
                for group in groups
                for word in group
                if word in clause
            )
            denied = DENIAL.match(clause[last:])
            actual = any(word in clause for word in ACTUAL)
            general = any(word in clause for word in GENERAL)
            if (
                denied
                or (general and not actual)
                or any(
                    word in clause
                    for word in ("가상상황", "가정하면", "의심된다면", "분실했다면")
                )
            ):
                if best.urgency == Urgency.NONE:
                    best = Incident(Urgency.INFORMATION, reason)
                continue
            if actual or reason in {"unauthorized", "exposure"} or "피해" in clause:
                return Incident(Urgency.URGENT, reason)
            best = Incident(Urgency.REVIEW, reason)
    return best


def context_conflict(question: str, *fields: str) -> bool:
    original = classify(question)
    for field in fields:
        signal = classify(field)
        if signal.urgency in {Urgency.URGENT, Urgency.REVIEW} and (
            original.urgency not in {Urgency.URGENT, Urgency.REVIEW}
            or signal.reason != original.reason
        ):
            return True
    return False
