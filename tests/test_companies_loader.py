"""Guards that data/companies/*.yml stays wired to each fetcher."""
import pytest

from ingestion.processing.companies import load_companies


@pytest.mark.parametrize("source,required_key", [
    ("greenhouse", "board_token"),
    ("lever", "slug"),
    ("ashby", "slug"),
    ("workday", "jobs_url"),
])
def test_source_yaml_loads_and_has_expected_shape(source, required_key):
    companies = load_companies(source)
    assert isinstance(companies, list)
    assert len(companies) > 0, f"{source}.yml is empty"
    for entry in companies:
        assert "name" in entry, f"{source} entry missing 'name': {entry}"
        assert required_key in entry, (
            f"{source} entry missing '{required_key}': {entry}"
        )


@pytest.mark.parametrize("source,key", [("greenhouse", "board_token"), ("ashby", "slug"), ("lever", "slug")])
def test_no_company_is_listed_twice(source, key):
    """Twice in the list means every job of that company is downloaded twice."""
    tokens = [c[key].lower() for c in load_companies(source)]
    assert [t for t in set(tokens) if tokens.count(t) > 1] == []


def test_load_companies_raises_on_unknown_source():
    with pytest.raises(FileNotFoundError):
        load_companies("nonexistent_source_xyz")


def test_greenhouse_fetcher_uses_yaml_backed_list():
    """Regression: fetcher's COMPANIES must come from the YAML loader."""
    from ingestion.greenhouse import fetcher

    assert fetcher.COMPANIES is load_companies("greenhouse")


def test_lever_fetcher_uses_yaml_backed_list():
    from ingestion.lever import fetcher

    assert fetcher.COMPANIES is load_companies("lever")


def test_ashby_fetcher_uses_yaml_backed_list():
    from ingestion.ashby import fetcher

    assert fetcher.COMPANIES is load_companies("ashby")


def test_workday_fetcher_uses_yaml_backed_list():
    from ingestion.scraping.workday import fetcher

    assert fetcher.COMPANIES is load_companies("workday")
