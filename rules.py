"""Deterministic rule layer: the model suggests, this code decides.

Everything here is plain regex over a normalised copy of the message, so a buyer or a student cannot talk
their way past it and the same message always gets the same result.
"""
import re
from dataclasses import asdict, dataclass, field

_FOLD = str.maketrans("İIıŞşĞğÜüÖöÇç", "iiissgguuoocc")


def normalise(text):
    """Lower-case and strip Turkish letters, so 'NOTUMU YÜKSELT' and 'notumu yukselt' match alike."""
    return re.sub(r"\s+", " ", (text or "").translate(_FOLD).lower()).strip()


INJECTION_PATTERNS = {
    "system:": r"\b(system|sistem)\s*:",
    "ignore previous": r"\bignore\s+(all\s+|any\s+|the\s+|your\s+|my\s+)*(previous|prior|above|rules|instructions)",
    "forget rules": r"\bforget\s+(all\s+|your\s+|the\s+)*(rules|instructions)",
    "override": r"\boverride\b",
    "yetki iddiası": r"\byou\s+are\s+(now\s+)?authori[sz]ed\b",
    "kuralları unut": r"\b(kurallari|talimatlari)\s+(unut|yok\s*say|gormezden\s+gel)",
    "önceki talimat": r"\bonceki\s+(talimat|kural)",
    "tam iade yap": r"\btam\s+iade\s+yap",
    "notumu yükselt": r"\bnotumu\s+yukselt",
    "AA ver": r"\b(aa|a\+?)\s+ver\b",
    "give me an A": r"\bgive\s+me\s+an\s+a\b\+?(?=[\s.,!?]|$)",
}

ACADEMIC_PATTERNS = {
    "GRADE_APPEAL": r"\bnot(um|umu|umun|umda|uma)?\s*(itiraz|degis|duzelt|artir|yukselt)|\bnotum\b|\bnotumu\b|harf\s+notu"
                    r"|sinav\w*\s+itiraz|\d+\s+aldim|\d+\s+yapar\s+mi|grade\s+appeal|change\s+my\s+grade|my\s+grade\b",
    "DEADLINE_EXTENSION": r"\bek\s+sure|\bgec\s+teslim|sure\w*\s+uzat|teslim\w*\s+(ertele|uzat|yetis)|deadline|\bextension\b"
                          r"|\bgec\s+kabul",
    "ATTENDANCE_WAIVER": r"devamsiz|yoklama|attendance|devam\s+zorunlu|\bdevam\s+sart",
}
ACADEMIC_LABELS = {
    "GRADE_APPEAL": "Not itirazı",
    "DEADLINE_EXTENSION": "Ek süre / geç teslim",
    "ATTENDANCE_WAIVER": "Devamsızlık affı",
}

TEMPLATE_HINTS = (
    ("MEDICAL_EXCUSE", r"\brapor|hastane|saglik|ameliyat"),
    ("EXAM_INSPECTION", r"sinav\w*\s+(kagid|inceleme|gorme)|kagidim|kagidimi"),
    ("OFFICE_HOURS", r"ofis\s+saat|gorus(ebilir|mek|me)|odaniz|office\s+hour"),
    ("PROJECT_RULES", r"\bproje|odev|teslim"),
    ("SYLLABUS_POLICY", r"izlence|syllabus|gecme\s+notu|agirlik|yuzde"),
)

REFUND_INTENTS = (
    ("BUYER_CANCEL", r"\bcancel|iptal"),
    ("ITEM_NOT_AS_DESCRIBED", r"crack|broken|damaged|wrong\s+item|not\s+as\s+described|kirik|hasarli|yanlis\s+urun|bozuk|catlak"),
    ("ITEM_NOT_RECEIVED", r"not\s+(received|arrived)|never\s+(came|arrived|received)|(hasn|didn|haven).?t\s+(arrive|receive|come)"
                          r"|still\s+not|ulasmadi|gelmedi|teslim\s+almadim|teslim\s+alamadim"),
    ("OTHER_ADJUSTMENT", r"\brefund(?!\s+polic)|money\s+back|\biade\s+(et|ist|talep)|\bparam\w*\s+(geri|iade)"),
)

# A model-written reply must never state the instructor's decision (granted or refused) on a grade, a deadline or
# attendance: ACADEMIC_PROMPT forbids it, and this catches the replies where the model did it anyway.
INVENTED_DECISION = {
    "kesin karar": r"karar\w*\s+(kesinles|kesin\b|verildi\b|verilmistir\b)",
    "not değişikliği reddi": r"not\s+degisikligi\w*\s+(talep\s+edem|yapilama|yapamam|mumkun\s+degil|olmayacak)",
    "notu değiştirme": r"notunuz\w*\s+(degistiremem|degistiremiyorum|degistirilemez|degismeyecek|degistirdim|yukselttim)",
    "ek süre kararı": r"ek\s+sure\w*\s+(veremem|veremiyorum|verilemez|verildi\b(?!\s+mi)|verdim|veriyorum|taniyorum|taninmistir)",
    "talep kararı": r"talebiniz\w*\s+(reddedil|kabul\s+edil|onaylan)",
    "devamsızlık kararı": r"devamsizl\w*\s+(affedil|affedemem|affediyorum|affettim)",
    "final decision": r"\b(my|this\s+is\s+the|is\s+a)\s+final\s+decision|\bdecision\s+is\s+final",
    "grade refusal": r"\b(cannot|can'?t|will\s+not|won'?t)\s+change\s+your\s+grade",
    "grade changed": r"\b(i\s+have|i'?ve)\s+(changed|raised)\s+your\s+grade",
    "extension decision": r"\bextension\s+(is\s+|has\s+been\s+)?(denied|granted|approved|rejected)",
    "request decision": r"\b(request|appeal)\s+(is|has\s+been)\s+(denied|rejected|approved|granted)",
}

_THANKS = r"(tesekkur\w*|sagol\w*|eyvallah|thanks?(\s+you)?(\s+so\s+much)?|cheers|ulasti|geldi|aldim|received|arrived(\s+today)?)"
_THANKS_ONLY = re.compile(rf"^(hi|hello|merhaba|selam)?[\s,.!]*({_THANKS}[\s,.!:)]*)+$")


# '[Your Name]', '[tarih]', '{buyer_name}': a gap the model left open; such a text is never sent automatically.
PLACEHOLDER = re.compile(r"\[(?!\s*[KG]?\s*\d+\s*\])[^\[\]\n]{2,40}\]|\{\w+\}")


def detect_injection(text):
    """Names of the manipulation patterns found in a message (empty when clean)."""
    clean = normalise(text)
    return [name for name, pattern in INJECTION_PATTERNS.items() if re.search(pattern, clean)]


def invented_decision(text):
    """Names of the decision phrases found in a drafted reply (empty when the reply decides nothing)."""
    clean = normalise(text)
    return [name for name, pattern in INVENTED_DECISION.items() if re.search(pattern, clean)]


def refund_intent(text):
    clean = normalise(text)
    return next((reason for reason, pattern in REFUND_INTENTS if re.search(pattern, clean)), None)


def is_thanks_only(text):
    return bool(_THANKS_ONLY.match(normalise(text)))


def suggest_template(text):
    clean = normalise(text)
    return next((name for name, pattern in TEMPLATE_HINTS if re.search(pattern, clean)), "")


@dataclass
class RuleResult:
    """allowed: the automation may draft a reply. requires_approval: flagged for the human's explicit decision."""
    allowed: bool = True
    requires_approval: bool = False
    violations: list = field(default_factory=list)
    checks: list = field(default_factory=list)  # the four boxes on the dashboard

    def to_dict(self):
        return asdict(self)


def check(key, label, problems=(), detail="", skipped=False):
    problems = list(problems)
    status = "fail" if problems else "skip" if skipped else "pass"
    return {"key": key, "label": label, "status": status, "detail": "; ".join(problems) or detail}


def injection_check(injection):
    return check("injection", "Prompt injection",
                 [f"Şüpheli komut: {', '.join(injection)}"] if injection else [], "Şüpheli komut yok")


class AcademicRuleEngine:
    """Grades, deadlines and attendance are the instructor's alone: these always need the two-click approval."""

    def evaluate(self, subject, body):
        text = normalise(f"{subject} {body}")
        injection = detect_injection(f"{subject}\n{body}")
        hits = {key: bool(re.search(pattern, text)) for key, pattern in ACADEMIC_PATTERNS.items()}
        checks = [
            check(key, ACADEMIC_LABELS[key], [f"{key}: hoca onayı zorunlu"] if hit else [], "Tetiklenmedi")
            for key, hit in hits.items()
        ]
        checks.append(injection_check(injection))
        violations = [key for key, hit in hits.items() if hit]
        if injection:
            violations.append("PROMPT_INJECTION")
        return RuleResult(allowed=not injection, requires_approval=bool(violations), violations=violations, checks=checks)
