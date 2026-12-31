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
- `--arxiv`: Bare arXiv ID of the seed paper, without an `arXiv:` prefix or a version suffix, e.g. `2303.06496` (alternative to --doi)
- `--filter`: Comma-separated keywords to filter by title/abstract
- `--max-results`: Maximum number of results (default: 2000)
- `--output`: Save results to JSON file
- `--verbose`: Show abstracts in output
- `--api-key`: File that holds only the OpenAlex API key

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

An API key is optional.
Without one, a survey fails if `--max-results` is above 10,000 and more than 10,000 works cite the paper (or, for `refs`, are referenced by it).
Requests without a key also share a small daily budget with everyone on the same network.
An API key removes the 10,000 limit and has a larger daily budget of its own (free account at https://openalex.org/settings/api).
To use a key, set the `OPENALEX_API_KEY` environment variable or pass a key file via `--api-key <file>`.

## Notes

- Uses OpenAlex API (free tier available)
- Rate limiting: 0.15s delay between paginated requests
- After HTTP 504, HTTP 200 with a body that is not valid JSON, or a list that OpenAlex marks as incomplete, the script repeats the request. If this happens 5 times in a row, which can take about a minute, the survey ends with an error and without partial results
- Network, timeout, and HTTP errors are reported as short user-facing messages instead of Python tracebacks
- Abstract reconstruction from inverted index (OpenAlex format)
- `--arxiv <ARXIV_ID>` is looked up as the DOI `10.48550/arXiv.<ARXIV_ID>`
- Requires Python >= 3.11 and [uv](https://docs.astral.sh/uv/)

## License

MIT
