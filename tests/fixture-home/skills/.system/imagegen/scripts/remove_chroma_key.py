import json
import sys


def main():
    print(json.dumps({"helper": "remove_chroma_key", "argv": sys.argv[1:]}))
    return 0
