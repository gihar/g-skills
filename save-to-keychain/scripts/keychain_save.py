#!/usr/bin/env python3
"""Сохраняет секрет в Связку ключей macOS так, чтобы его значение не проходило
через контекст модели.

Значение скрипт принимает только из скрытого ввода: из системного диалога, когда
у процесса нет терминала (команду запускает агент), или из терминала без эха,
когда скрипт запускает сам пользователь. Аргумента, переменной окружения и stdin
для значения нет.

Команды:
    check SERVICE [--account ИМЯ] [--keychain ФАЙЛ]
        Сообщает, есть ли запись. Значение не читает.
    save SERVICE [--account ИМЯ] [--update] [--keychain ФАЙЛ]
        Запрашивает значение у пользователя, записывает и читает обратно.

Вывод: первая строка — `ключ=значение ...` (при вводе значения добавляется `trimmed=N` —
сколько пробельных символов срезано по его краям), дальше — объяснение. Значение секрета
не печатается ни при каком исходе.

Код выхода:
    0 — успешно;                              2 — неверные аргументы;
    3 — запись существует, нужен --update;    4 — ввод отменён или пуст;
    5 — ошибка Связки ключей или диалога;     6 — записано, но чтение вернуло другое значение.
"""
import argparse
import os
import re
import subprocess
import sys

SECURITY = "/usr/bin/security"
OSASCRIPT = "/usr/bin/osascript"
DIALOG_TIMEOUT_S = 90
MAX_SECRET_LEN = 4096
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")
PROMPT = "Секрет для «%s» (учётная запись %s). Ввод не отображается: "

EXIT_USAGE, EXIT_EXISTS, EXIT_CANCELLED, EXIT_FAILED, EXIT_VERIFY = 2, 3, 4, 5, 6

DIALOG_APPLESCRIPT = """on run argv
\tset d to display dialog (item 2 of argv) with title (item 1 of argv) default answer "" with hidden answer buttons {"Отмена", "Сохранить"} default button "Сохранить" giving up after %d
\tif gave up of d then error "DIALOG_TIMEOUT"
\treturn text returned of d
end run
""" % DIALOG_TIMEOUT_S

_secret = ""  # введённое значение — нужно только, чтобы замаскировать его в случайном выводе


def scrub(text):
    return text.replace(_secret, "***") if _secret else text


def emit(*lines):
    sys.stdout.write(scrub("\n".join(lines)) + "\n")
    sys.stdout.flush()


class Cancelled(Exception):
    """Пользователь не ввёл значение."""


class Failed(Exception):
    """Связка ключей или диалог не отработали."""


class Keychain:
    def __init__(self, path):
        if path:
            path = os.path.abspath(os.path.expanduser(path))
            if not os.path.isfile(path):
                raise Failed("файл Связки ключей не найден: %s" % path)
            self.path = path
            self.label = os.path.basename(path)
        else:
            self.path = None
            self.label = self._default_label()

    def _default_label(self):
        try:
            proc = subprocess.run([SECURITY, "default-keychain", "-d", "user"],
                                  capture_output=True, text=True, encoding="utf-8")
            return proc.stdout.strip().strip('"').rsplit("/", 1)[-1] or "стандартная"
        except OSError:
            return "стандартная"

    def _run(self, args):
        return subprocess.run([SECURITY] + args, capture_output=True, text=True,
                              encoding="utf-8", errors="replace")

    def find(self, service, account, with_password=False):
        """Возвращает (найдено, значение или ''). Код 44 у security — записи нет."""
        args = ["find-generic-password", "-s", service, "-a", account]
        if with_password:
            args.append("-w")
        if self.path:
            args.append(self.path)
        proc = self._run(args)
        if proc.returncode == 0:
            return True, proc.stdout
        if proc.returncode == 44:
            return False, ""
        raise Failed("Связка ключей отказала (код %d): %s" % (proc.returncode, proc.stderr.strip()))

    def add(self, service, account, secret, update):
        args = ["add-generic-password"]
        if update:
            args.append("-U")
        args += ["-s", service, "-a", account, "-w", secret]
        if self.path:
            args.append(self.path)
        return self._run(args)


def default_account():
    name = os.environ.get("USER") or ""
    if not name:
        try:
            import pwd
            name = pwd.getpwuid(os.getuid()).pw_name
        except (ImportError, KeyError):
            name = "default"
    return name


def name_argument(value):
    if not NAME_RE.match(value):
        raise argparse.ArgumentTypeError(
            "недопустимое имя %r: латиница, цифры, точка, дефис, подчёркивание; для службы ещё «/»" % value)
    return value


def build_parser():
    parser = argparse.ArgumentParser(
        prog="keychain_save", description="Сохраняет секрет в Связку ключей macOS из скрытого ввода.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "save"):
        command = commands.add_parser(name)
        command.add_argument("service", type=name_argument)
        command.add_argument("--account", type=name_argument, default=default_account())
        command.add_argument("--keychain", help="файл связки ключей; по умолчанию — стандартная")
        if name == "save":
            command.add_argument("--update", action="store_true",
                                 help="перезаписать существующую запись")
    return parser


def read_from_terminal(service, account):
    """Скрытый ввод в терминале: эхо выключено, длина не ограничена."""
    import termios
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    new = list(old)
    new[3] &= ~termios.ECHO
    try:
        termios.tcsetattr(fd, termios.TCSAFLUSH, new)
        sys.stdout.write(PROMPT % (service, account))
        sys.stdout.flush()
        line = sys.stdin.readline()
        sys.stdout.write("\n")
        sys.stdout.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, old)
    return line.rstrip("\r\n") if line else ""


def read_from_dialog(service, account):
    """Системный диалог со скрытым полем; возвращает введённый текст."""
    manual = "Запустите команду в своём Терминале — там сработает скрытый ввод."
    text = ("Сохранить секрет для «%s»?\nУчётная запись: %s\n\n"
            "Вставьте или введите значение. Оно не появится в чате и не будет выведено на экран."
            % (service, account))
    try:
        proc = subprocess.run([OSASCRIPT, "-", "Связка ключей", text], input=DIALOG_APPLESCRIPT,
                              capture_output=True, text=True, encoding="utf-8",
                              timeout=DIALOG_TIMEOUT_S + 15)
    except OSError as exc:
        raise Failed("системный диалог недоступен (%s). %s" % (exc.strerror, manual))
    except subprocess.TimeoutExpired:
        raise Cancelled("диалог не ответил за %d секунд" % DIALOG_TIMEOUT_S)
    error = proc.stderr.strip()
    if proc.returncode == 0:
        return proc.stdout.rstrip("\n")
    if "(-128)" in error:
        raise Cancelled("вы нажали «Отмена»")
    if "DIALOG_TIMEOUT" in error or "(-2700)" in error:
        raise Cancelled("диалог закрылся через %d секунд без ввода" % DIALOG_TIMEOUT_S)
    raise Failed("системный диалог не открылся: %s. %s"
                 % (scrub(error) or "код выхода %d" % proc.returncode, manual))


def read_secret(service, account):
    reader = read_from_terminal if sys.stdin.isatty() else read_from_dialog
    return reader(service, account)


def cmd_check(args, keychain):
    exists, _ = keychain.find(args.service, args.account)
    emit("status=%s service=%s account=%s keychain=%s"
         % ("exists" if exists else "missing", args.service, args.account, keychain.label),
         "Запись «%s» %s." % (args.service, "уже есть в Связке ключей" if exists else "отсутствует"))
    return 0


def cmd_save(args, keychain):
    global _secret
    service, account = args.service, args.account
    head = "service=%s account=%s keychain=%s" % (service, account, keychain.label)
    exists, _ = keychain.find(service, account)
    if exists and not args.update:
        emit("status=exists " + head,
             "Запись «%s» уже есть. Для перезаписи запустите с --update — "
             "только после явного согласия пользователя." % service)
        return EXIT_EXISTS
    try:
        entered = read_secret(service, account)
    except Cancelled as exc:
        emit("status=cancelled " + head, "Значение не получено: %s. Ничего не изменено." % exc)
        return EXIT_CANCELLED
    _secret = entered.strip()
    trimmed = len(entered) - len(_secret)
    head += " trimmed=%d" % trimmed
    if not _secret:
        emit("status=cancelled " + head, "Значение не получено: пустой ввод. Ничего не изменено.")
        return EXIT_CANCELLED
    if len(_secret) > MAX_SECRET_LEN:
        _secret = ""
        emit("status=failed " + head,
             "Значение длиннее %d символов — похоже на ошибку вставки. Ничего не изменено." % MAX_SECRET_LEN)
        return EXIT_USAGE
    proc = keychain.add(service, account, _secret, args.update)
    if proc.returncode != 0:
        if proc.returncode == 45:
            emit("status=exists " + head, "Запись «%s» уже есть — она появилась во время этого запуска." % service)
            return EXIT_EXISTS
        emit("status=failed " + head, "Связка ключей отказала (код %d): %s"
             % (proc.returncode, scrub(proc.stderr.strip())))
        return EXIT_FAILED
    try:
        found, stored = keychain.find(service, account, with_password=True)
    except Failed:
        found, stored = False, ""
    if not found or stored.rstrip("\n") != _secret:
        emit("status=written verified=false " + head,
             "Запись сделана, но чтение вернуло другое значение или отказало. "
             "Не используйте этот секрет — повторите сохранение с --update.")
        return EXIT_VERIFY
    lines = ["Секрет сохранён в Связку ключей и прочитан обратно без расхождений.",
             "Запись: «%s», учётная запись %s, связка %s." % (service, account, keychain.label)]
    if trimmed:
        lines.append("По краям введённого значения срезано пробельных символов: %d." % trimmed)
    emit("status=saved action=%s verified=true %s" % ("updated" if exists else "created", head), *lines)
    return 0


def main(argv):
    if sys.platform != "darwin" or not os.path.exists(SECURITY):
        emit("status=failed error=скрипт работает только на macOS с программой %s" % SECURITY)
        return EXIT_FAILED
    args = build_parser().parse_args(argv)  # ошибки аргументов печатает argparse, код 2
    try:
        keychain = Keychain(args.keychain)
        if args.command == "check":
            return cmd_check(args, keychain)
        return cmd_save(args, keychain)
    except Failed as exc:
        emit("status=failed error=%s" % exc, "Ничего не изменено. %s" % exc)
        return EXIT_FAILED
    except KeyboardInterrupt:
        emit("status=cancelled", "Ввод прерван. Ничего не изменено.")
        return EXIT_CANCELLED
    except Exception as exc:  # без трассировки: в ней может оказаться команда со значением
        emit("status=failed error=%s: %s" % (type(exc).__name__, exc),
             "Непредвиденная ошибка. Выполните check, чтобы узнать состояние записи.")
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
