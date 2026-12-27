"""Формат ответа: разбор мыслей, проверка структуры, применение команд <fix>. Только стандартная библиотека."""
import re

MAX_EDITS = 4   # правок в мыслях
MAX_FIX = 2     # исправлений в конечном ответе

# --------------------------------------------------------------- <fix>
_IN = r"((?:(?!</?(?:fix|old|new)>).)*)"
FIX = re.compile(rf"<fix>\s*<old>{_IN}</old>\s*<new>{_IN}</new>\s*</fix>", re.S)
_TAG = re.compile(r"</?(?:fix|old|new)>")
_FENCE = re.compile(r"[ \t]{0,3}(`{3,}|~{3,})")


def _code_end(s, i):
    """Если в позиции i начинается код (блок или `строка`), вернуть его конец, иначе None."""
    if s[i] in " \t`~" and (i == 0 or s[i - 1] == "\n"):
        m = _FENCE.match(s, i)
        if m:
            c = m[1]
            e = re.compile(rf"^[ \t]{{0,3}}{re.escape(c[0])}{{{len(c)},}}[ \t]*$", re.M)
            nl = s.find("\n", m.end())
            f = e.search(s, nl + 1) if nl >= 0 else None
            return f.end() if f else len(s)     # незакрытый блок тянется до конца
    if s[i] == "`" and (i == 0 or s[i - 1] != "`"):
        n = len(re.match(r"`+", s[i:])[0])
        f = re.compile(rf"(?<!`)`{{{n}}}(?!`)").search(s, i + n)
        if f and "\n" not in s[i:f.end()]:
            return f.end()
        return i + n
    return None


def _broken_end(s, i):
    """Где кончается сломанная команда, начавшаяся в i."""
    c = s.find("</fix>", i)
    n = s.find("<fix>", i + 5)
    if c >= 0 and (n < 0 or c < n):
        return c + 6
    e = s.find("\n", i)
    e = len(s) if e < 0 else e
    return min(e, n) if n >= 0 else e


def _glue(out, s, i):
    """Команда вырезана: убрать лишний пробел или пустую строку на её месте. Вернуть новые out, i."""
    if (not out or out.endswith("\n")) and i < len(s) and s[i] == "\n":
        return out, i + 1                       # команда занимала всю строку
    if not out or out[-1] in " \t\n":
        while i < len(s) and s[i] in " \t":
            i += 1
    if out.endswith(" ") and (i >= len(s) or s[i] in "\n.,;:!?)"):
        out = out.rstrip(" \t")
    return out, i


def apply_fixes(s, max_fix=MAX_FIX):
    """Применить команды. Возвращает (чистый текст, [применённые], [ошибки формата])."""
    out, done, errors, i, n = "", [], [], 0, 0
    while i < len(s):
        e = _code_end(s, i)
        if e:
            out += s[i:e]
            i = e
            continue
        m = _TAG.match(s, i) if s[i] == "<" else None
        if not m:
            out += s[i]
            i += 1
            continue
        if m[0] != "<fix>":                     # одинокий </fix>, <old>... вне команды
            errors.append({"type": "лишний тег", "text": m[0]})
            out, i = _glue(out, s, m.end())
            continue
        f = FIX.match(s, i)
        if not f:
            e = _broken_end(s, i)
            errors.append({"type": "сломанная команда", "text": s[i:e][:200]})
            out, i = _glue(out, s, e)
            continue
        n += 1
        old, new = f[1], f[2]
        p = out.rfind(old) if old else -1
        if n > max_fix:
            errors.append({"type": "лишний fix", "text": f[0][:200]})
        elif not old:
            errors.append({"type": "пустой old", "text": f[0][:200]})
        elif old == new:
            errors.append({"type": "fix ничего не меняет", "text": f[0][:200]})
        elif p < 0:
            errors.append({"type": "old не найден", "text": f[0][:200]})
        else:
            out = out[:p] + new + out[p + len(old):]
            done.append({"old": old, "new": new})
        out, i = _glue(out, s, f.end())
    return out.strip(), done, errors


# --------------------------------------------------------------- мысли
_LIM = re.compile(r"^\[ПРАВОК:\s*(\d+)\][ \t]*$", re.M)
_SEC = re.compile(r"^\[(ПЛАН|ПРАВОК:\s*\d+|ЧЕРНОВИК|ПРАВКА\s+\d+|ГОТОВО)\][ \t]*", re.M)


def split(text):
    """Разделить на (мысли | None, ответ). Мысли None, если <think> нет или он не закрыт."""
    t = text.strip()
    if not t.startswith("<think>"):
        return None, t
    a, sep, b = t[7:].partition("</think>")
    return (a.strip("\n"), b.strip()) if sep else (None, "")


def parse(text):
    """Разобрать полный вывод модели. errors пуст = формат верный."""
    think, raw = split(text)
    r = {"think": think, "answer_raw": raw, "plan": "", "limit": None, "draft": None, "edits": [], "errors": []}
    er = r["errors"]
    r["answer"], r["fixes"], r["fix_errors"] = apply_fixes(raw)
    if think is None:
        er.append("нет закрытого <think>")
        return r
    ms = list(_SEC.finditer(think))
    names, nums = [], []
    for k, m in enumerate(ms):
        body = think[m.end():ms[k + 1].start() if k + 1 < len(ms) else len(think)].strip()
        nm = m[1].split()[0].rstrip(":")
        names.append(nm)
        if nm == "ПЛАН":
            r["plan"] = body
        elif nm == "ПРАВОК":
            r["limit"] = int(re.search(r"\d+", m[1])[0])
        elif nm == "ЧЕРНОВИК":
            r["draft"] = body
        elif nm == "ПРАВКА":
            nums.append(int(re.search(r"\d+", m[1])[0]))
            r["edits"].append(body)
        elif body:
            er.append("текст после [ГОТОВО]")
    n, L = len(r["edits"]), r["limit"]
    want = ["ПЛАН"] + (["ЧЕРНОВИК"] if r["draft"] is not None else []) + ["ПРАВОК"] + ["ПРАВКА"] * n + ["ГОТОВО"]
    if names != want:
        er.append("не тот порядок разделов: " + " ".join(names))
    if ms and think[:ms[0].start()].strip():
        er.append("текст до [ПЛАН]")
    if not r["plan"]:
        er.append("пустой план")
    if nums != list(range(1, n + 1)):
        er.append("номера правок не по порядку")
    if L is not None:
        if L > MAX_EDITS:
            er.append(f"лимит {L} больше {MAX_EDITS}")
        if n > L:
            er.append(f"правок {n} при лимите {L}")
        if L > 0 and not r["draft"]:
            er.append("нет черновика")
        if L > 0 and n == 0:
            er.append("обещаны правки, но их нет")
    if not r["answer"]:
        er.append("пустой ответ")
    if "<think>" in think or "<think>" in raw or "</think>" in raw:
        er.append("лишний тег think")
    if _TAG.search(think):
        er.append("fix внутри мыслей")
    return r


# --------------------------------------------------------------- пустые правки
_EMPTY = re.compile(r"(вс[её]\s+(верно|правильно|хорошо|в порядке|корректно)|ошибок\s+(нет|не)|без\s+изменений|"
                    r"ничего\s+(не\s+)?(менять|меняю|исправлять)|изменени[йя]\s+не\s+(нужн|треб)|правк[аи]\s+не\s+(нужн|треб))", re.I)
_PAIR = re.compile(r"Было:\s*(.+?)\s*\n\s*Стало:\s*(.+)", re.S)
norm = lambda s: re.sub(r"\s+", " ", s).strip(" \"'«»`.\n").lower()


def edit_problem(edit, before):
    """Почему правка пустая (None = правка настоящая). before = черновик и прошлые правки."""
    p = _PAIR.search(edit)
    if p:
        a, b = norm(p[1]), norm(p[2])
        if a == b or not b:
            return "ничего не меняет"
        if a not in norm(before):
            return "меняет то, чего не было"
        return None
    if _EMPTY.search(edit):
        return "пустая правка"
    seen = set(re.findall(r"\w+", before.lower()))
    new = [w for w in re.findall(r"\w+", edit.lower()) if w not in seen]
    return None if len(new) >= 3 else "нет нового текста"


def thoughts(plan, draft, edits):
    """Мысли по порядку: план, черновик, число правок (решается после черновика), правки. Без черновика только простые вопросы."""
    ed = "".join(f"[ПРАВКА {i}]\n{e['why']}\nБыло: {e['old']}\nСтало: {e['new']}\n" for i, e in enumerate(edits, 1))
    return f"[ПЛАН]\n{plan}\n" + (f"[ЧЕРНОВИК]\n{draft.strip()}\n" if draft else "") + f"[ПРАВОК: {len(edits)}]\n{ed}[ГОТОВО]"


def build(think, answer):
    """Собрать полный текст ответа ассистента."""
    return f"<think>\n{think.strip()}\n</think>\n\n{answer.strip()}"
