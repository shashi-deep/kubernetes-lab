"""Send every manifest to the API server, first without the policies and then with them.

python demo.py
"""

from admission import cases, install_policies, make_namespace, refusal, remove_policies


def main() -> None:
    manifests = {**cases("good"), **cases("bad")}
    make_namespace()
    remove_policies()
    before = {name: refusal(manifest) for name, manifest in manifests.items()}
    install_policies()
    print(f"{'manifest':<28}{'before':<10}after")
    for name, manifest in manifests.items():
        answer = refusal(manifest)
        first = "refused" if before[name] else "accepted"
        print(f"{name:<28}{first:<10}{'refused, ' + answer if answer else 'accepted'}")


if __name__ == "__main__":
    main()
