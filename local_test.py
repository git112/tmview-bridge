import os
import sys


def load_env(path=".env"):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key, value)


load_env()

import handler


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    path = sys.argv[1] if len(sys.argv) > 1 else "/health"
    params = dict(arg.split("=", 1) for arg in sys.argv[2:])
    result = handler.lambda_handler({"rawPath": path, "queryStringParameters": params}, None)
    print(result["statusCode"])
    print(result["body"][:2000])


if __name__ == "__main__":
    main()
