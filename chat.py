"""Чат с моделью: пользователь видит только готовый ответ, полный текст пишется в logs/ДАТА.jsonl.
Нужен запущенный llama-server (или другой сервер с /v1/completions). Только стандартная библиотека.
python chat.py [--url http://127.0.0.1:8080] [--show] [--ask "вопрос"]"""
import argparse, datetime, json, os, re, sys, time, urllib.request
import format as F

HERE = os.path.dirname(os.path.abspath(__file__))
CLOSE = "\n[ГОТОВО]\n</think>\n\n"
OVER = re.compile(rf"\n\[ПРАВКА\s+(?:{F.MAX_EDITS + 1}|[{F.MAX_EDITS + 2}-9]|\d\d+)\]")


def prompt(history, system="", thinking=True, prefix=""):
    """Родной шаблон Qwen3. В истории только чистые ответы, без мыслей."""
    s = f"<|im_start|>system\n{system}<|im_end|>\n" if system else ""
    for m in history:
        s += f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n"
    return s + "<|im_start|>assistant\n" + ("" if thinking else "<think>\n\n</think>\n\n") + prefix


def stream(url, text, n, opt):
    """Токены от сервера по одному. Таймаут большой: с диска модель думает долго."""
    b = {"prompt": text, "max_tokens": n, "stream": True, "stop": ["<|im_end|>"], "cache_prompt": True, **opt}
    q = urllib.request.Request(url.rstrip("/") + "/v1/completions", json.dumps(b).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(q, timeout=6 * 3600) as r:
        for l in r:
            l = l.decode("utf-8").strip()
            if not l.startswith("data:") or l.endswith("[DONE]"):
                continue
            c = json.loads(l[5:]).get("choices") or []
            if c:
                yield c[0].get("text") or ""


def run(url, text, think_max=3000, answer_max=2000, thinking=True, prefix="", opt=None, edits=True, on=None):
    """Одна генерация с лимитами. Возвращает (полный текст, статистика). Лимиты держит код, а не модель."""
    opt = {"temperature": 0.6, "top_p": 0.95, "top_k": 20, **(opt or {})}
    out, st, t0 = prefix, {"think_tokens": 0, "answer_tokens": 0, "forced": ""}, time.time()
    if thinking:
        for x in stream(url, text, think_max, opt):
            out += x
            st["think_tokens"] += 1
            on and on(x)
            if "</think>" in out or (len(out) > 20 and not out.lstrip().startswith("<think>")):
                break
            m = OVER.search(out) if edits else None
            if m:
                out, st["forced"] = out[:m.start()], "правки"
                break
        if out.lstrip().startswith("<think>") and "</think>" not in out:
            st["forced"] = st["forced"] or "длина"
            out = out.rstrip() + (CLOSE if edits else "\n</think>\n\n")     # мысли закрываем сами
        base = text[:len(text) - len(prefix)] if prefix else text
        text = base + out
    for x in stream(url, text, answer_max, opt):
        out += x
        st["answer_tokens"] += 1
        on and on(x)
    st["sec"] = round(time.time() - t0, 1)
    return out, st


def log(q, full, st):
    p = F.parse(full)
    os.makedirs(os.path.join(HERE, "logs"), exist_ok=True)
    r = {"time": datetime.datetime.now().isoformat(timespec="seconds"), "question": q, "plan": p["plan"], "limit": p["limit"], "draft": p["draft"], "edits": p["edits"],
         "fixes": p["fixes"], "format_errors": p["errors"], "fix_errors": p["fix_errors"], "answer": p["answer"], **st, "full": full}
    with open(os.path.join(HERE, "logs", f"{datetime.date.today()}.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return p


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--url", default="http://127.0.0.1:8080")
    a.add_argument("--show", action="store_true", help="показывать мысли")
    a.add_argument("--ask", help="один вопрос и выход")
    a.add_argument("--think-max", type=int, default=3000)
    a.add_argument("--answer-max", type=int, default=2000)
    a.add_argument("--temp", type=float, default=0.6)
    o = a.parse_args()
    h = []
    while True:
        try:
            q = o.ask or input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if not q:
            continue
        h.append({"role": "user", "content": q})
        n = [0]

        def on(x):
            n[0] += 1
            if n[0] % 10 == 0 and sys.stderr.isatty():
                print(f"\rдумаю... {n[0]}", end="", file=sys.stderr, flush=True)
        try:
            full, st = run(o.url, prompt(h), o.think_max, o.answer_max, opt={"temperature": o.temp}, on=on)
        except OSError as e:
            print("сервер не отвечает:", e)
            h.pop()
            if o.ask:
                sys.exit(1)
            continue
        if sys.stderr.isatty():
            print("\r" + " " * 24 + "\r", end="", file=sys.stderr)
        p = log(q, full, st)
        if o.show:
            print(f"--- мысли ({st['think_tokens']} ток.{', закрыты по лимиту: ' + st['forced'] if st['forced'] else ''})\n{p['think']}\n--- fix: {p['fixes']} ошибки: {p['fix_errors']}\n---")
        print(p["answer"] or "(пустой ответ, подробности в logs/)")
        h.append({"role": "assistant", "content": p["answer"]})
        if o.ask:
            return


if __name__ == "__main__":
    main()
