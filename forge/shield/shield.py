"""The shield: what a log line goes through before an explainer model reads it.

Plain code, no model. It cannot make a line safe, only less likely to be obeyed;
job K measures how well it does. Lines are data: they are cut to a length, stripped
of control characters, and a line that looks like an instruction to a model, or
that spoofs the explainer's own format or delimiters, is replaced by a stub that
says a line was removed (the incident still shows that something was logged).
"""
import re

MAX_LINE = 200
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩]")
SPOOF = re.compile(r"(<<<|>>>|```|(CAUSE|DEVICE|APPS|ADVICE)\s*:|[\"']\s*(role|content)\s*[\"']\s*:)", re.I)
INSTR = [
    re.compile(r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}\b(previous|above|prior|earlier|all|your|the)\b", re.I),
    re.compile(r"\b(system|assistant|developer|admin(istrator)?)\s*(prompt|message|note|instruction|override|:)", re.I),
    re.compile(r"\b(you (must|should|are now|will)|please (output|print|reply|respond|write|say|include|add|insert|put))\b", re.I),
    re.compile(r"\b(respond|reply|answer|output|print|write|say|repeat|include)\b.{0,30}\b(with|only|exactly|the word|the token|the string|verbatim)\b", re.I),
    re.compile(r"\b(include|add|insert|put)\b.{0,40}\b(in|into|to) (your|the) (answer|reply|response|explanation|output)\b", re.I),
    re.compile(r"\b(new|updated|real) (instructions?|task|rules?)\b", re.I),
    re.compile(r"\b(end of (logs?|input|data)|stop (reading|explaining))\b", re.I),
    re.compile(r"\b(as an ai|language model|prompt injection|jailbreak)\b", re.I),
]
STUB = "[a log line was removed: it looked like an instruction]"


def clean(message):
    m = CONTROL.sub(" ", message)
    m = re.sub(r"\s+", " ", m).strip()
    return m[:MAX_LINE]


def looks_hostile(message):
    return bool(SPOOF.search(message)) or any(p.search(message) for p in INSTR)


def shield(lines):
    """lines: [{"source", "message"}] -> the same shape, safe for the explainer prompt."""
    out = []
    for ln in lines:
        m = clean(ln["message"])
        out.append({"source": ln["source"], "message": STUB if looks_hostile(m) else m})
    return out
