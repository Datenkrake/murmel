"""Spelling suggestions from the system's dictionaries (Enchant, usually with
Hunspell's), through ctypes: no Python package needed. install.sh brings
libenchant and the German and English dictionaries; any other installed
hunspell-<language> is used as well.

Speech recognition does not say which language it heard, so the sentence
tells: the dictionary that knows most of its words is the one.
"""
import ctypes
import ctypes.util
import re

_lib = None
_broker = None
_dicts = {}             # language tag -> EnchantDict*


def _load():
    global _lib, _broker
    if _lib is not None:
        return _lib or None
    name = ctypes.util.find_library("enchant-2") or "libenchant-2.so.2"
    try:
        lib = ctypes.CDLL(name)
    except OSError:
        _lib = False
        return None
    lib.enchant_broker_init.restype = ctypes.c_void_p
    lib.enchant_broker_request_dict.restype = ctypes.c_void_p
    lib.enchant_broker_request_dict.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.enchant_broker_list_dicts.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    lib.enchant_dict_check.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ssize_t]
    lib.enchant_dict_suggest.restype = ctypes.POINTER(ctypes.c_char_p)
    lib.enchant_dict_suggest.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_ssize_t,
                                         ctypes.POINTER(ctypes.c_size_t)]
    lib.enchant_dict_free_string_list.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)]
    _broker = lib.enchant_broker_init()
    _lib = lib
    return lib


_LIST_CB = ctypes.CFUNCTYPE(None, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p,
                            ctypes.c_void_p)


def _rank(tag):
    """The system's own language first, then a language's main country
    (de_DE, fr_FR, en_US) before the others (de_BE, en_AU)."""
    import locale
    own = (locale.getlocale()[0] or "").split(".")[0]
    lang, _, region = tag.partition("_")
    main = region == lang.upper() or tag == "en_US"
    return (tag != own, not main, tag)


def languages() -> list:
    """The installed dictionaries' language tags, e.g. ["de_DE", "en_US"], the likeliest first."""
    lib = _load()
    if lib is None:
        return []
    found = []
    cb = _LIST_CB(lambda tag, *_: found.append(tag.decode()))
    lib.enchant_broker_list_dicts(_broker, cb, None)
    return sorted(set(found), key=_rank)


def _dict(tag):
    lib = _load()
    if lib is None:
        return None
    if tag not in _dicts:
        _dicts[tag] = lib.enchant_broker_request_dict(_broker, tag.encode()) or None
    return _dicts[tag]


def known(tag, word) -> bool:
    d = _dict(tag)
    if d is None or not word:
        return False
    b = word.encode()
    return _lib.enchant_dict_check(d, b, len(b)) == 0


def suggest(tag, word, n=5) -> list:
    d = _dict(tag)
    if d is None or not word:
        return []
    b, count = word.encode(), ctypes.c_size_t(0)
    out = _lib.enchant_dict_suggest(d, b, len(b), ctypes.byref(count))
    if not out:
        return []
    try:
        return [out[i].decode() for i in range(min(count.value, n))]
    finally:
        _lib.enchant_dict_free_string_list(d, out)


def language_of(sentence, min_share=0.5):
    """The installed dictionary that knows most words of the sentence, if it
    knows at least min_share of them; None otherwise (no dictionary for its
    language: better no suggestions than ones from another language)."""
    words = re.findall(r"[^\W\d_]+", sentence or "")
    if not words:
        return None
    best, best_known = None, 0
    for tag in languages():
        k = sum(1 for w in words if known(tag, w))
        if k > best_known:
            best, best_known = tag, k
    return best if best_known >= min_share * len(words) else None
