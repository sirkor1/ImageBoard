"""Проверка общедоступных политик GitHub без ключей оператора или VPS."""
import argparse
import os
from urllib.error import HTTPError

from remote import RELEASE_SCOPES, check_environment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    scopes = ["staging", "infra-plan", "infra-apply", *RELEASE_SCOPES]
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--production", action="store_true", help="проверить также отдельный production")
    group.add_argument("--scope", choices=[*scopes, "production"], help="проверить один профиль")
    args = parser.parse_args()
    if args.scope:
        scopes = ["release-staging" if args.scope == "staging" and os.getenv("IB_PERMIT") else args.scope]
    elif args.production:
        scopes.append("production")
    failed = False
    for scope in scopes:
        try:
            check_environment(scope)
            print(scope, "— разрешена только main, проверены правила защиты")
            continue
        except HTTPError as exc:
            print(scope, "— HTTP", exc.code)
        except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            print(scope, "—", type(exc).__name__)
        failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
