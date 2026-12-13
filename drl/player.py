"""drehmal-ru: the player's command, in Russian.

Finds the game folder with Drehmal, asks which save to translate (or makes a
new Russian one), then translates or updates it, builds the overlay pack and
switches the game to Russian. Every question has a default; --yes takes the
defaults and refuses when the choice is ambiguous.
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from . import discover as DI
from . import gamedir as G
from . import inputs as IN


class Abort(Exception):
    pass


KIND = {
    "english": "английская, будет переведена",
    "russian": "русская, будет обновлена до текущего перевода",
    "partial": "недоделанная установка, будет сделана заново",
    "other": "другая версия карты, не подходит",
}


def _utf8():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


class UI:
    def __init__(self, yes=False, out=None, inp=None):
        self.yes = yes
        self.out = out or sys.stdout
        self.inp = inp or sys.stdin

    def say(self, *lines):
        for ln in lines:
            print(ln, file=self.out, flush=True)

    def ask(self, prompt, default=""):
        if self.yes:
            return default
        print(f"{prompt} [{default}]: " if default else f"{prompt}: ", end="", file=self.out, flush=True)
        line = self.inp.readline()
        if not line:
            raise Abort("нет ответа (ввод закрыт); запустите с --yes или укажите выбор в параметрах")
        return line.strip() or default

    def confirm(self, prompt):
        ans = self.ask(f"{prompt} (д/н)", "д").lower()
        return ans in ("д", "да", "y", "yes", "l")  # "l" is "д" typed in the English layout

    def progress(self, label, total):
        """A callback(done) drawing one line of progress."""
        tty = self.out.isatty() if hasattr(self.out, "isatty") else False
        state = {"shown": -1, "t": 0.0}

        def cb(done):
            pct = int(done * 100 / total) if total else 100
            step = 1 if tty else 25
            if pct // step == state["shown"] // step and pct < 100:
                return
            if tty and pct < 100 and time.monotonic() - state["t"] < 0.2:
                return
            state["shown"], state["t"] = pct, time.monotonic()
            if tty:
                end = "\n" if pct >= 100 else ""
                print(f"\r  {label}: {pct}%", end=end, file=self.out, flush=True)
            else:
                print(f"  {label}: {pct}%", file=self.out, flush=True)
        return cb


# --------------------------------------------------------------------------
# choices


def choose_game(args, ui):
    if args.game_dir:
        path = os.path.abspath(os.path.expanduser(args.game_dir))
        if not os.path.isdir(path):
            raise Abort(f"папка {path} не найдена")
        return path
    found = DI.find()
    if len(found) == 1:
        g = found[0]
        ui.say(f"Папка игры: {g.path} ({g.launcher}, {g.label})")
        if ui.yes or ui.confirm("Работаем с ней?"):
            return g.path
    elif found:
        if ui.yes:
            raise Abort("найдено несколько папок с Drehmal; укажите нужную: --game-dir <папка>")
        ui.say("Нашёл несколько папок игры с Drehmal:")
        for k, g in enumerate(found, 1):
            what = f"сохранений карты: {len(g.saves)}" if g.saves else "ресурспак или моды карты"
            ui.say(f"  {k}) {g.path}  ({g.launcher}, {g.label}; {what})")
        ans = ui.ask("Номер папки", "1")
        if ans.isdigit() and 1 <= int(ans) <= len(found):
            return found[int(ans) - 1].path
        raise Abort("нет такого номера")
    else:
        ui.say("Не нашёл папку игры с Drehmal.")
    if ui.yes:
        raise Abort("укажите папку игры (где лежат saves/ и options.txt): --game-dir <папка>")
    path = ui.ask("Путь к папке игры (где лежат saves/ и options.txt)")
    path = os.path.abspath(os.path.expanduser(path.strip('"')))
    if not os.path.isdir(path):
        raise Abort(f"папка {path} не найдена")
    return path


def save_folder(game, name):
    """The folder name in saves/ that `name` means (as written there: on a system that ignores the
    case of names, "world" opens "World", and backups go by the name as written)."""
    sd = os.path.join(game, "saves")
    try:
        names = [n for n in os.listdir(sd) if os.path.isdir(os.path.join(sd, n))]
    except OSError:
        names = []
    if name in names:
        return name
    same = [n for n in names if n.casefold() == name.casefold()]
    if len(same) == 1:
        return same[0]
    raise Abort(f"в {sd} нет сохранения «{name}»")


def choose_save(args, ui, game):
    """(save path or None, new save?, new save name or None)."""
    saves = G.list_saves(game)
    if args.new_save:
        return None, True, args.name
    if args.save:
        name = save_folder(game, args.save)
        if name.endswith(".partial"):  # an interrupted new save: finished as a new save
            return None, True, name.removesuffix(".partial")
        return os.path.join(game, "saves", name), False, None
    usable = [s for s in saves if s.kind in ("english", "russian", "partial")]
    for s in saves:
        if s.kind == "other":
            ui.say(f"  «{s.name}»: {KIND['other']}, пропускаю")
    if not usable:
        ui.say("Сохранений Drehmal 2.2.2f нет: сделаю новое русское сохранение.")
        return None, True, args.name
    if ui.yes:
        if len(usable) == 1:
            s = usable[0]
            return (None, True, s.name) if s.kind == "partial" else (s.path, False, None)
        raise Abort("сохранений карты несколько; укажите --save <имя папки> или --new-save")
    ui.say("Сохранения Drehmal в этой папке:")
    for k, s in enumerate(usable, 1):
        ver = f" (перевод {s.state.get('tool')})" if s.state and s.state.get("tool") and s.kind == "russian" else ""
        ui.say(f"  {k}) «{s.name}» — {KIND[s.kind]}{ver}")
    ui.say(f"  н) новое сохранение «{G.unique_name(game)}»")
    ans = ui.ask("Что делаем", "1").lower()
    if ans in ("н", "y", "n", "new"):
        return None, True, args.name
    if ans.isdigit() and 1 <= int(ans) <= len(usable):
        s = usable[int(ans) - 1]
        return (None, True, s.name) if s.kind == "partial" else (s.path, False, None)
    raise Abort("нет такого варианта")


# --------------------------------------------------------------------------
# runs


def do_restore(args, ui, game):
    with G.RunLock(game):  # not while a run in this game folder is changing it
        return _restore(args, ui, game)


def _restore(args, ui, game):
    names = [s for s in G.list_saves(game) if G.list_backups(game, s.name, G.save_id(s.path))]
    if args.save:
        want = save_folder(game, args.save).removesuffix(".partial")
        names = [s for s in names if s.name == want]
    if not names:
        raise Abort("резервных копий нет")
    if len(names) > 1 and ui.yes:
        raise Abort("копии есть у нескольких сохранений; укажите --save <имя папки>")
    s = names[0]
    if len(names) > 1:
        for k, x in enumerate(names, 1):
            ui.say(f"  {k}) «{x.name}»")
        ans = ui.ask("Номер сохранения", "1")
        if not (ans.isdigit() and 1 <= int(ans) <= len(names)):
            raise Abort("нет такого номера")
        s = names[int(ans) - 1]
    bs = G.restore_targets(game, s.name, G.save_id(s.path))
    if not bs:
        raise Abort("резервных копий нет")
    n_save, back, added = G.backup_contents(bs)
    what = ([f"файлы сохранения «{s.name}» ({n_save})"] if n_save else []) + back
    if added:
        what.append("удалю " + ", ".join(added))
    stopped = " (он был прерван)" if G.unfinished(bs[-1]) else ""
    ui.say(f"Верну к состоянию до последнего запуска{stopped}: {'; '.join(what) or 'нечего'}.")
    if n_save:
        ui.say("Всё, что изменилось в этих файлах сохранения после (в том числе прогресс в игре), тоже откатится.")
    if not (ui.yes or ui.confirm("Продолжить?")):
        raise Abort("отменено")
    G.restore(game, s.path, bs, log=ui.say)
    return 0


def do_install(args, ui, game):
    save, new, name = choose_save(args, ui, game)
    if new:
        what = f"Сделаю новое сохранение «{name or G.unique_name(game)}» из оригинальных архивов карты " \
               f"и переведу его."
    else:
        s = G.classify(save)
        if s is None or s.kind == "other":
            raise Abort(f"«{os.path.basename(save)}» — не сохранение Drehmal {IN.MAP_VERSION}")
        verb = "Обновлю русское" if s.kind == "russian" else "Переведу"
        what = f"{verb} сохранение «{os.path.basename(save)}» (изменённые файлы сохраню в " \
               f"{G.BACKUPS}/; вернуть: drehmal-ru --restore)."
    ui.say(what, "Ещё соберу ресурспак перевода и включу русский язык в options.txt (остальные настройки "
                 "не трогаю).")
    missing = G.missing_mods(game)
    if missing and not args.mods:
        ui.say(f"В mods/ нет {len(missing)} из {len(IN.load()['mods'])} модов карты; "
               f"докачать их: запустите с --mods.")
    if not (ui.yes or ui.confirm("Начинаем?")):
        raise Abort("отменено")
    t0 = time.monotonic()
    rep = G.run(game, save=save, new_save=new, name=name, archives=args.archives, mods=args.mods,
                low_disk=args.low_disk, procs=args.procs, log=lambda m: ui.say(m), progress=ui.progress)
    mins = (time.monotonic() - t0) / 60
    ui.say("", f"Готово за {mins:.0f} мин." if mins >= 1 else "Готово.")
    if "mods_added" in rep:
        ui.say(f"Модов добавлено в mods/: {rep['mods_added']}.")
    if not new:
        ui.say(f"Изменено файлов сохранения: {rep['files']}; датапаков: {len(rep['datapacks'])}.")
        if rep.get("unknown_texts"):
            ui.say(f"Текстов, написанных не картой (ваши книги, таблички), оставлено как есть: "
                   f"{rep['unknown_texts']}.")
    ui.say(f"Ресурспак перевода: {'обновлён' if rep['overlay_changed'] else 'без изменений'}; "
           f"options.txt: {'изменён' if rep['options_changed'] else 'без изменений'}.")
    ui.say(f"Сохранение: {rep['save']}",
           "Запускайте Minecraft 1.20.1 с Fabric из этой же папки игры; язык уже русский, ресурспак "
           "перевода включён поверх ресурспака карты.")
    if args.verify:
        diffs = G.verify(rep["save"], game, whole_save=new, procs=args.procs)
        if diffs:
            ui.say("Проверка: установка отличается от эталона:", *[f"  {d}" for d in diffs[:20]])
            return 1
        ui.say("Проверка: установка совпадает с эталоном." if new else
               "Проверка: датапаки и ресурспак перевода совпадают с эталоном (мир, в котором уже играли, "
               "с эталоном не сравнивается).")
    return 0


def parser():
    ap = argparse.ArgumentParser(prog="drehmal-ru", add_help=False,
                                 description="Русский перевод карты Drehmal: APOTHEOSIS 2.2.2f (Minecraft 1.20.1).")
    ap.add_argument("-h", "--help", action="help", help="показать эту справку")
    ap.add_argument("--game-dir", metavar="ПАПКА", help="папка игры (где saves/ и options.txt); без неё ищу сам")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--save", metavar="ИМЯ", help="папка сохранения в saves/, которую перевести или обновить")
    g.add_argument("--new-save", action="store_true", help="сделать новое русское сохранение")
    ap.add_argument("--name", metavar="ИМЯ", help="имя нового сохранения")
    ap.add_argument("--archives", metavar="ПАПКА", action="append", default=[],
                    help="папка с уже скачанными файлами (shard_*.zip, ресурспак, моды); можно несколько раз")
    ap.add_argument("--mods", action="store_true", help="докачать недостающие моды карты в mods/")
    ap.add_argument("--low-disk", action="store_true", help="удалять каждый архив сразу после распаковки")
    ap.add_argument("--verify", action="store_true", help="после установки сверить её с эталоном")
    ap.add_argument("--restore", action="store_true", help="вернуть файлы из последней резервной копии")
    ap.add_argument("-y", "--yes", action="store_true", help="не задавать вопросов")
    ap.add_argument("--procs", type=int, metavar="N", help="сколько процессов переводят мир")
    ap.add_argument("--version", action="version", version=f"drehmal-ru {G.tool_version()}",
                    help="показать версию")
    return ap


def main(argv=None, ui=None):
    _utf8()
    args = parser().parse_args(argv)
    ui = ui or UI(args.yes)
    try:
        ui.say(f"Drehmal: APOTHEOSIS {IN.MAP_VERSION} — русский перевод, версия {G.tool_version()}")
        game = choose_game(args, ui)
        if args.restore:
            return do_restore(args, ui, game)
        return do_install(args, ui, game)
    except (Abort, G.GameDirError) as ex:
        ui.say(f"Остановлено: {ex}")
        return 1
    except KeyboardInterrupt:
        ui.say("", "Прервано. Запустите снова: программа продолжит с того места, где остановилась.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
