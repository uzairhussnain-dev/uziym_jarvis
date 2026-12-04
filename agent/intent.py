"""
agent/intent.py — cheap, local intent detection (no AI call):
  * which tool groups a request needs (only those are sent to Groq),
  * whether it is a multi-step task that deserves a plan.
"""
import re

KEYWORDS = {
    "info": r"weather|temperature|rain|forecast|air quality|aqi|smog|prayer|namaz|salah|azan|fajr|zuhr|dhuhr|asr|"
            r"maghrib|isha|sehri|iftar|news|headline|cricket|score|match|dollar|rupee|euro|riyal|dirham|pound|"
            r"currency|rate|convert|briefing|good morning|موسم|بارش|نماز|اذان|فجر|ظہر|عصر|مغرب|عشاء|خبر|ڈالر|"
            r"روپے|کرکٹ|سکور",
    "reminders": r"remind|reminder|timer|alarm|wake me|یاد دلا|ٹائمر|الارم",
    "lists": r"\blist\b|to-?do|shopping|grocery|forget|memories|remember|فہرست|لسٹ",
    "apps": r"\bopen\b|launch|start|run\b|website|youtube|play\b|song|video|folder|file|pdf|document|downloads?|"
            r"کھولو|چلاؤ|گانا|ویڈیو|یوٹیوب|فائل",
    "system": r"volume|louder|quieter|mute|brightness|bright|dim|pause|resume|next song|previous|lock|battery|"
              r"charg|bluetooth|earbuds|headphones|disturb|screenshot|cpu|ram|memory usage|disk|system|"
              r"wi-?fi|internet|record|shut ?down|restart|reboot|sleep|suspend|log ?out|close|quit|kill|"
              r"process|program|running|window|workspace|minimi|maximi|"
              r"آواز|روشنی|بیٹری|بلوٹوتھ",
    "keys": r"\btype\b|write|copy|paste|clipboard|tab\b|scroll|zoom|full ?screen|go back|refresh|press|key|shortcut|"
            r"select|translate|grammar|summari[sz]e|explain this|read this|dictat|ٹائپ|لکھو|ترجمہ",
    "comms": r"whats ?app|message|contact|number|send|واٹس ایپ|میسج|نمبر",
    "mouse": r"mouse|cursor|pointer|click|double.?click|right.?click|کلک|ماؤس",
    "web": r"search|google|look up|find out|latest|who is|what is the price|website|online|internet|تلاش",
    "settings": r"voice",
}
DEFAULT = ["info", "apps", "reminders"]          # nothing matched: the most common needs
MULTI_RX = re.compile(r"\b(and then|then|after that|afterwards|also|first|finally|step|prepare|set up|"
                      r"get .* ready)\b|[,;].*\band\b|پھر|اور اس کے بعد", re.I)


def select_groups(text, history_groups=()):
    t = text.lower()
    groups = ["core"]
    for g, rx in KEYWORDS.items():
        if re.search(rx, t, re.I):
            groups.append(g)
    if len(groups) == 1:
        groups += [g for g in history_groups if g not in groups] or DEFAULT
    return groups


def is_multi_step(text):
    t = text.strip()
    return len(t.split()) >= 7 and bool(MULTI_RX.search(t))
