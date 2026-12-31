"""Проверка общедоступных политик GitHub без ключей оператора или VPS."""
import argparse
from urllib.error import HTTPError

import remote
from remote import RELEASE_SCOPES, check_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scopes = list(RELEASE_SCOPES)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before-switch", action="store_true",
                       help="проверить сохранение подтверждения на всех четырёх окружениях до переключения")
    group.add_argument("--production", action="store_true", help="проверить также отдельный production")
    group.add_argument("--scope", choices=[*scopes, "production"], help="проверить один профиль")
    args = parser.parse_args()
    if args.scope:
        scopes = [args.scope]
    elif args.production:
        scopes.append("production")
    failed = False
    for scope in scopes:
        try:
            if args.before_switch:
                path = "environments/" + scope
                remote.check_policy(remote.public(path), remote.public(path + "/deployment-branch-policies"))
            else:
                check_environment(scope)
            print(scope, "— разрешена только main, проверены правила защиты")
            continue
        except HTTPError as exc:
            print(scope, "— HTTP", exc.code)
        except remote.PolicyError as exc:
            print(scope, "—", exc)
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            print(scope, "—", type(exc).__name__)
        failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
