"""Devanagari -> casual Roman Hindi ("Hinglish") for caption text.

Whisper transcribes Hindi in Devanagari. Creators write Hinglish in Roman letters, so each word
is mapped through a dictionary of very common words, then a rule-based transliteration with
schwa deletion. Latin words pass through unchanged. Word timings are untouched.
"""
from __future__ import annotations

import re

_COMMON = {
    "है": "hai", "हैं": "hain", "हूँ": "hoon", "हूं": "hoon", "था": "tha", "थी": "thi", "थे": "the",
    "हो": "ho", "होगा": "hoga", "होगी": "hogi", "होता": "hota", "होती": "hoti", "होते": "hote",
    "का": "ka", "की": "ki", "के": "ke", "को": "ko", "से": "se", "में": "mein", "मे": "mein",
    "पर": "par", "पे": "pe", "ने": "ne", "भी": "bhi", "ही": "hi", "तो": "toh", "और": "aur",
    "या": "ya", "कि": "ki", "जो": "jo", "ये": "ye", "यह": "yeh", "वो": "woh", "वह": "woh",
    "यहाँ": "yahan", "यहां": "yahan", "वहाँ": "wahan", "वहां": "wahan", "कहाँ": "kahan", "कहां": "kahan",
    "क्या": "kya", "क्यों": "kyun", "कैसे": "kaise", "कैसा": "kaisa", "कौन": "kaun", "कब": "kab",
    "कितना": "kitna", "कितने": "kitne", "कितनी": "kitni", "कोई": "koi", "कुछ": "kuch", "सब": "sab",
    "सबको": "sabko", "सबसे": "sabse", "बहुत": "bahut", "बस": "bas", "अब": "ab", "अभी": "abhi",
    "फिर": "phir", "लेकिन": "lekin", "मगर": "magar", "क्योंकि": "kyunki", "इसलिए": "isliye",
    "मैं": "main", "मै": "main", "मुझे": "mujhe", "मेरा": "mera", "मेरी": "meri", "मेरे": "mere",
    "हम": "hum", "हमें": "humein", "हमारा": "hamara", "तू": "tu", "तुम": "tum", "तुझे": "tujhe",
    "तुम्हें": "tumhein", "तेरा": "tera", "तेरी": "teri", "तुम्हारा": "tumhara", "आप": "aap",
    "आपको": "aapko", "आपका": "aapka", "उसे": "use", "उसको": "usko", "उसका": "uska", "उसकी": "uski",
    "इसे": "ise", "इसका": "iska", "इसकी": "iski", "उन": "un", "इन": "in", "उनको": "unko",
    "भाई": "bhai", "भैया": "bhaiya", "यार": "yaar", "दोस्त": "dost", "अरे": "arre", "अरे यार": "arre yaar",
    "हाँ": "haan", "हां": "haan", "नहीं": "nahi", "नही": "nahi", "ना": "na", "मत": "mat",
    "ठीक": "theek", "अच्छा": "achha", "अच्छी": "achhi", "सही": "sahi", "गलत": "galat", "मतलब": "matlab",
    "बात": "baat", "लोग": "log", "चीज़": "cheez", "चीज": "cheez", "समय": "samay", "टाइम": "time",
    "कर": "kar", "करो": "karo", "करना": "karna", "करता": "karta", "करती": "karti", "करते": "karte",
    "किया": "kiya", "कर रहा": "kar raha", "रहा": "raha", "रही": "rahi", "रहे": "rahe", "गया": "gaya",
    "गई": "gayi", "गये": "gaye", "गए": "gaye", "जा": "ja", "जाओ": "jao", "जाना": "jana", "जाता": "jata",
    "आ": "aa", "आओ": "aao", "आया": "aaya", "आई": "aayi", "आना": "aana", "दे": "de", "दो": "do",
    "दिया": "diya", "ले": "le", "लो": "lo", "लिया": "liya", "देख": "dekh", "देखो": "dekho",
    "देखा": "dekha", "देखना": "dekhna", "बोल": "bol", "बोलो": "bolo", "बोला": "bola", "सुन": "sun",
    "सुनो": "suno", "चल": "chal", "चलो": "chalo", "चला": "chala", "रुक": "ruk", "रुको": "ruko",
    "मिल": "mil", "मिला": "mila", "पता": "pata", "समझ": "samajh", "लगता": "lagta", "लग": "lag",
    "चाहिए": "chahiye", "सकता": "sakta", "सकती": "sakti", "सकते": "sakte", "वाला": "wala", "वाली": "wali",
    "वाले": "wale", "जैसे": "jaise", "ऐसे": "aise", "ऐसा": "aisa", "ऐसी": "aisi", "वैसे": "waise",
    "पागल": "pagal", "मस्त": "mast", "बकवास": "bakwas", "ज़बरदस्त": "zabardast", "जबरदस्त": "zabardast",
    "कमाल": "kamaal", "गेम": "game", "वीडियो": "video", "गाड़ी": "gaadi", "पुलिस": "police", "प्लीज": "please",
    "सॉरी": "sorry", "ओके": "okay", "ओह": "oh", "वाह": "wah", "हे": "hey", "अरे वाह": "arre wah",
    "एक": "ek", "दो ": "do", "तीन": "teen", "चार": "chaar", "पांच": "paanch", "दस": "das", "सौ": "sau",
    "नमस्ते": "namaste", "स्कूल": "school", "ज़िन्दगी": "zindagi", "जिंदगी": "zindagi", "इंडिया": "India",
    "सर": "sir", "मैडम": "madam", "मोबाइल": "mobile", "फोन": "phone", "लाइव": "live", "चैनल": "channel",
    "सब्सक्राइब": "subscribe", "लाइक": "like", "शेयर": "share", "ट्रेंडिंग": "trending", "वायरल": "viral",
    "आज": "aaj", "कल": "kal", "रात": "raat", "दिन": "din", "घर": "ghar", "पैसा": "paisa", "पैसे": "paise",
}

_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
    "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d",
    "ध": "dh", "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r",
    "ल": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
    "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "ड़": "r", "ढ़": "rh", "फ़": "f", "य़": "y",
}
_NUKTA = {"क़": "क़", "ख़": "ख़", "ग़": "ग़", "ज़": "ज़", "ड़": "ड़", "ढ़": "ढ़",
          "फ़": "फ़", "य़": "य़"}
_IND_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e",
               "ऐ": "ai", "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
_MATRAS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
           "ृ": "ri", "ॉ": "o", "ॅ": "e"}
_VIRAMA = "्"
_NASAL = {"ं": "n", "ँ": "n", "ः": "h"}
_NUKTA_MARK = "़"
_DEVA = re.compile(r"[ऀ-ॿ]")
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


def has_devanagari(text: str) -> bool:
    return bool(_DEVA.search(text))


def _syllables(word: str) -> list[list]:
    """Parse into syllables: [onset_consonants(str), vowel(str|None=inherent), coda(str)]."""
    # normalise precomposed nukta letters
    for k, v in _NUKTA.items():
        word = word.replace(k, v)
    out: list[list] = []
    i, n = 0, len(word)
    while i < n:
        ch = word[i]
        if ch in _IND_VOWELS:
            out.append(["", _IND_VOWELS[ch], ""])
            i += 1
        elif ch in _CONS:
            onset = ""
            while i < n and word[i] in _CONS:
                base = word[i]
                i += 1
                if i < n and word[i] == _NUKTA_MARK:
                    base += _NUKTA_MARK
                    i += 1
                onset += _CONS.get(base, _CONS.get(base[0], ""))
                if i < n and word[i] == _VIRAMA:
                    i += 1
                    continue          # conjunct: keep collecting consonants
                break
            vowel: str | None = None
            if i < n and word[i] in _MATRAS:
                vowel = _MATRAS[word[i]]
                i += 1
            out.append([onset, vowel, ""])
        elif ch in _NASAL and out:
            out[-1][2] += _NASAL[ch]
            i += 1
        elif ch == _NUKTA_MARK or ch == _VIRAMA:
            i += 1
        else:
            out.append([ch, "", ""])   # passthrough char (punctuation, latin)
            i += 1
    return out


def _translit_word(word: str) -> str:
    syl = _syllables(word)
    n = len(syl)
    inherent = [s[1] is None for s in syl]   # syllable with an implicit 'a'
    keep = [True] * n
    # right-to-left schwa deletion
    for i in range(n - 1, -1, -1):
        if not inherent[i]:
            continue
        if i == n - 1 and n > 1 and syl[i][2] == "":
            keep[i] = False
        elif 0 < i < n - 1 and keep[i - 1] and (not inherent[i + 1] or keep[i + 1]):
            nxt_explicit = not inherent[i + 1]
            if nxt_explicit and syl[i + 1][1] not in ("", None):
                keep[i] = False
    out = []
    for i, (onset, vowel, coda) in enumerate(syl):
        if vowel is None:
            vowel = "a" if keep[i] else ""
        out.append(onset + vowel + coda)
    text = "".join(out)
    text = text.replace("aaa", "aa")
    return text


def to_hinglish_word(word: str) -> str:
    if not has_devanagari(word):
        return word
    stripped = word.strip("।,.?!…\"'()-–—")
    lead = word[: len(word) - len(word.lstrip("।,.?!…\"'()-–—"))]
    trail = word[len(lead) + len(stripped):]
    core = _COMMON.get(stripped)
    if core is None:
        core = _translit_word(stripped.translate(_DIGITS))
    trail = trail.replace("।", ".")
    return lead + core + trail


def to_hinglish_text(text: str) -> str:
    return " ".join(to_hinglish_word(w) for w in text.split())
