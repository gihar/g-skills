#!/usr/bin/env python3
"""Контрактные тесты scripts/keychain_save.py.

Работают только во временной связке ключей: рабочую login.keychain-db не трогают
и системный диалог не открывают (ввод идёт через псевдотерминал). Диалог
проверяется вручную запуском save без терминала.

Запуск: python3 scripts/test_keychain_save.py   (код выхода 0 — все тесты прошли)
"""
import os
import pty
import shutil
import subprocess
import sys
import tempfile
import time

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keychain_save.py")
KEYCHAIN_PASSWORD = "testpw"
NEW = "sk-test-NEW-0123456789abcdef"
UPDATED = "sk-test-UPDATED-0123456789abcdef"
LONG = "sk-proj-" + "A" * 164
PROMPT_MARK = "Ввод не отображается"

results = []


def sh(*args):
    """Запускает команду настройки теста; сбой звучит сразу, а не замалчивается."""
    proc = subprocess.run(args, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError("%s — код %d: %s"
                           % (args[1] if len(args) > 1 else args[0], proc.returncode, proc.stderr.strip()))
    return proc


def check(name, condition, detail=""):
    results.append(condition)
    print(("PASS  " if condition else "FAIL  ") + name + ("" if condition else "\n      " + detail))


class TempKeychain:
    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="keychain-save-test-")
        self.path = os.path.join(self.dir, "test.keychain")
        sh("security", "create-keychain", "-p", KEYCHAIN_PASSWORD, self.path)
        sh("security", "set-keychain-settings", self.path)
        sh("security", "unlock-keychain", "-p", KEYCHAIN_PASSWORD, self.path)

    def seed(self, service, account, value):
        sh("security", "add-generic-password", "-s", service, "-a", account, "-w", value, self.path)

    def stored(self, service, account):
        proc = sh("security", "find-generic-password", "-s", service, "-a", account, "-w", self.path)
        return None if proc.returncode != 0 else proc.stdout.rstrip("\n")

    def close(self):
        try:
            sh("security", "delete-keychain", self.path)
        except RuntimeError as exc:
            print("FAIL  уборка: временная связка не удалена — %s" % exc)
            return False
        shutil.rmtree(self.dir, ignore_errors=True)
        return True


def run(args, typed=None):
    """Без typed — обычный запуск без терминала; с typed — псевдотерминал, и значение
    вводится, когда скрипт печатает запрос."""
    cmd = [sys.executable, SCRIPT] + args
    if typed is None:
        proc = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        return proc.returncode, proc.stdout + proc.stderr
    master, slave = pty.openpty()
    proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave)
    os.close(slave)
    out, typed_done = b"", False
    while True:
        try:
            data = os.read(master, 4096)
        except OSError:
            break
        if not data:
            break
        out += data
        if not typed_done and PROMPT_MARK.encode() in out:
            time.sleep(0.3)
            os.write(master, typed.encode() + b"\n")
            typed_done = True
    rc = proc.wait(timeout=30)
    os.close(master)
    return rc, out.decode("utf-8", "replace")


def main():
    keychain = TempKeychain()
    kc = ["--keychain", keychain.path]
    account = os.environ.get("USER", "")
    outputs = []

    def record(output):
        outputs.append(output)
        return output

    try:
        rc, out = record(run(["check", "llm/openai"] + kc))
        check("check: отсутствующая запись даёт status=missing и код 0",
              rc == 0 and "status=missing service=llm/openai" in out, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["save", "llm/openai"] + kc, typed=NEW))
        check("save: новая запись — status=saved, action=created, verified=true, trimmed=0",
              rc == 0 and "status=saved action=created verified=true service=llm/openai" in out
              and "trimmed=0" in out,
              "rc=%s\n%s" % (rc, out))
        check("save: значение в связке совпадает с введённым",
              keychain.stored("llm/openai", account) == NEW, "в связке другое значение")

        rc, out = record(run(["check", "llm/openai"] + kc))
        check("check: существующая запись даёт status=exists",
              rc == 0 and "status=exists service=llm/openai" in out, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["save", "llm/openai"] + kc))
        check("save без --update: код 3, status=exists, без запроса ввода",
              rc == 3 and "status=exists" in out and PROMPT_MARK not in out, "rc=%s\n%s" % (rc, out))
        check("save без --update: значение не изменено",
              keychain.stored("llm/openai", account) == NEW, "значение перезаписано")

        rc, out = record(run(["save", "llm/openai", "--update"] + kc, typed=UPDATED))
        check("save --update: status=saved, action=updated",
              rc == 0 and "status=saved action=updated verified=true" in out, "rc=%s\n%s" % (rc, out))
        check("save --update: значение в связке заменено",
              keychain.stored("llm/openai", account) == UPDATED, "значение не заменено")

        rc, out = record(run(["save", "llm/openai", "--update"] + kc, typed=LONG))
        check("save: значение в 172 символа сохраняется целиком",
              rc == 0 and keychain.stored("llm/openai", account) == LONG, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["save", "llm/openai", "--update"] + kc, typed=UPDATED + "  "))
        check("save: пробелы по краям обрезаются, и скрипт об этом сообщает (trimmed=2)",
              rc == 0 and "trimmed=2" in out and "срезано пробельных символов: 2" in out
              and keychain.stored("llm/openai", account) == UPDATED,
              "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["save", "llm/openai", "--update"] + kc, typed=""))
        check("save: пустой ввод — код 4, status=cancelled, значение не изменено",
              rc == 4 and "status=cancelled" in out and keychain.stored("llm/openai", account) == UPDATED,
              "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["save", "llm/openai", "--account", "work"] + kc, typed=NEW))
        check("save --account work: отдельная запись, стандартная учётная запись не затронута",
              rc == 0 and keychain.stored("llm/openai", "work") == NEW
              and keychain.stored("llm/openai", account) == UPDATED, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["check", "llm/openai", "--account", "nobody"] + kc))
        check("check: другая учётная запись — status=missing",
              rc == 0 and "status=missing" in out, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["check", "llm/openai", "--keychain", keychain.path + ".nope"]))
        check("несуществующий файл связки — код 5, status=failed",
              rc == 5 and "status=failed" in out and "не найден" in out, "rc=%s\n%s" % (rc, out))

        rc, out = record(run(["check", "bad name"]))
        check("недопустимое имя службы — код 2", rc == 2, "rc=%s\n%s" % (rc, out))
        rc, out = record(run(["save", "llm/openai", "--update", "--extra"]))
        check("неизвестный аргумент — код 2, значение не изменено",
              rc == 2 and keychain.stored("llm/openai", account) == UPDATED, "rc=%s\n%s" % (rc, out))

        leaked = [secret for secret in (NEW, UPDATED, LONG)
                  if any(secret in output for output in outputs)]
        check("ни один вывод скрипта не содержит значения секрета", not leaked,
              "утекло: %s" % leaked)
    finally:
        removed = keychain.close()
    check("уборка: временная связка ключей удалена", removed)

    print("\nПройдено %d из %d" % (sum(1 for r in results if r), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
