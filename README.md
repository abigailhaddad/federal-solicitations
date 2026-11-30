# RFP Watch

Each week's federal services and construction solicitations and sources-sought notices on SAM.gov, with values read from their documents (each with the sentence it came from) and a few notices picked out.

## Links

- Dataset: [abigailhaddad/federal-solicitations](https://huggingface.co/datasets/abigailhaddad/federal-solicitations) on Hugging Face; read its card before using it
- Website: [rfp-watch.abigailhaddad.com](https://rfp-watch.abigailhaddad.com)
- How this is made: [rfp-watch.abigailhaddad.com/about](https://rfp-watch.abigailhaddad.com/about)
- Sign up: [rfp-watch.abigailhaddad.com/#subscribe](https://rfp-watch.abigailhaddad.com/#subscribe)
- Field checks: [docs/checks](docs/checks)

## How it works

- Weekly run, end to end: [weekly.py](src/solicitations/weekly.py), scheduled by [weekly.yml](.github/workflows/weekly.yml)
- Prompts and model settings, and every word of the email, website and feed (`text:`, including the name, which is the Buttondown tag): [prompts.yaml](src/solicitations/prompts.yaml); fields and their rules: [fields.py](src/solicitations/fields.py)
- Checks: [check.py](src/solicitations/check.py) and the samples in [sample.py](src/solicitations/sample.py)
- Post, website and email: [digest.py](src/solicitations/digest.py), [site.py](src/solicitations/site.py), [email.py](src/solicitations/email.py); the site is deployed by [deploy.yml](.github/workflows/deploy.yml)
- Shared SAM.gov client, text extraction and quote matching: [federal-ja-documents](https://github.com/abigailhaddad/federal-ja-documents), pinned in [pyproject.toml](pyproject.toml)

## Running locally

Requires [uv](https://docs.astral.sh/uv/) and poppler (`pdftotext`).

```sh
uv sync
uv run pytest
uv run python -m solicitations.weekly --help
```

Spotted a wrong value? [Open an issue](https://github.com/abigailhaddad/federal-solicitations/issues/new).

## License

Code: MIT ([LICENSE](LICENSE)).
