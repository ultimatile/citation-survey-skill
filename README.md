# Citation Survey Skill

Survey citing or referenced papers using the [OpenAlex API](https://openalex.org/).

A [Claude Code](https://docs.anthropic.com/en/docs/claude-code) skill that finds follow-up papers, references, or related literature for a specific paper identified by DOI or arXiv ID.

## Installation

```bash
claude plugin marketplace add ultimatile/citation-survey-skill
claude plugin install citation-survey
```

## Usage

### Find papers that cite a given work

```bash
uv run scripts/citation_survey.py citing --doi <DOI>
uv run scripts/citation_survey.py citing --arxiv <ARXIV_ID>
```

### Find references of a given work

```bash
uv run scripts/citation_survey.py refs --doi <DOI>
```

### Filter results by keywords in title/abstract

```bash
uv run scripts/citation_survey.py citing --doi <DOI> --filter "keyword1,keyword2"
```

### Save results to JSON

```bash
uv run scripts/citation_survey.py citing --doi <DOI> --output results.json
```

### Show abstracts

```bash
uv run scripts/citation_survey.py citing --doi <DOI> --verbose
```

## Options

- `direction`: `citing` (papers that cite this work) or `refs` (references of this work)
- `--doi`: DOI of the seed paper
- `--arxiv`: arXiv ID of the seed paper (alternative to --doi)
- `--filter`: Comma-separated keywords to filter by title/abstract
- `--max-results`: Maximum number of results (default: 2000)
- `--output`: Save results to JSON file
- `--verbose`: Show abstracts in output
- `--api-key`: File containing OpenAlex API key

## Examples

Find papers citing Hackl et al. (2020) about Kähler geometry:

```bash
uv run scripts/citation_survey.py citing --doi 10.21468/SciPostPhys.9.4.048 --filter "variational principle,kähler,neural quantum"
```

Find references of a paper by arXiv ID:

```bash
uv run scripts/citation_survey.py refs --arxiv 2004.01015
```

## API Key

OpenAlex API requires an API key (free account at https://openalex.org/settings/api).
Set `OPENALEX_API_KEY` environment variable or pass a key file via `--api-key <file>`.
The script works without a key but with stricter rate limits.

## Notes

- Uses OpenAlex API (free tier available)
- Rate limiting: 0.15s delay between paginated requests
- Network, timeout, and HTTP errors are reported as short user-facing messages instead of Python tracebacks
- Abstract reconstruction from inverted index (OpenAlex format)
- `--arxiv` takes the bare arXiv ID, such as `2303.06496`, without an `arXiv:` prefix or a version suffix; it is looked up as the DOI `10.48550/arXiv.<ARXIV_ID>`
- Requires Python >= 3.11 and [uv](https://docs.astral.sh/uv/)

## License

MIT
