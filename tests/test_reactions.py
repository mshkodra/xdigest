from xdigest import cards
from xdigest.models import Take, WrittenItem
from xdigest.pipeline.write_reactions import kept_reactions


def _story(max_reactions=2):
    def p(pid, author, text):
        return {
            "post_id": pid,
            "author": author,
            "text": text,
            "urls": [],
            "url": f"https://x.com/{author}/status/{pid}",
        }

    return {
        "max_reactions": max_reactions,
        "posts": [
            p("1", "lab", "Atlas-2 is out: 0.40 USD per million tokens."),
            p("2", "kat", "Ran Atlas-2 on our evals: 12% better on code."),
            p("3", "gus", "Pricing is good but no batch API yet."),
            p("4", "eli", "Also tried it."),
        ],
    }


def test_keeps_valid_takes_in_order_up_to_the_cap():
    item = {
        "reactions": [
            {"post_id": "1", "summary": "The lead, already quoted."},
            {"post_id": "2", "summary": "12% better on their code evals."},
            {"post_id": "9", "summary": "Not in the story."},
            {"post_id": "3", "summary": "No batch API yet."},
            {"post_id": "4", "summary": "Over the cap."},
        ]
    }
    takes = kept_reactions(item, _story())
    assert [(t.handle, t.url) for t in takes] == [
        ("kat", "https://x.com/kat/status/2"),
        ("gus", "https://x.com/gus/status/3"),
    ]


def test_drops_a_take_with_a_number_not_in_its_post():
    item = {"reactions": [{"post_id": "3", "summary": "Costs 40% less than rivals."}]}
    assert kept_reactions(item, _story()) == []


def test_no_takes_when_the_section_allows_none():
    item = {"reactions": [{"post_id": "2", "summary": "12% better."}]}
    assert kept_reactions(item, _story(max_reactions=0)) == []
    assert kept_reactions({}, _story()) == []


def _item(takes, body="Atlas-2 ships."):
    return WrittenItem(
        1,
        "important",
        "Atlas-2",
        "release",
        body,
        "https://n.example/a",
        8.0,
        quote_handle="lab",
        quote_text="q" * 300,
        quote_url="https://x.com/lab/status/1",
        takes=takes,
    )


def test_card_lists_reactions_after_the_quote():
    desc = cards.item_card(
        _item([Take("kat", "12% better on code.", "https://x.com/kat/status/2")])
    )
    desc = desc["description"]
    assert desc.index("> **@lab**") < desc.index("**Reactions**")
    assert "• **@kat**: 12% better on code. ([post](https://x.com/kat/status/2))" in desc


def test_long_card_drops_reactions_before_the_quote():
    takes = [Take(f"u{i}", "x" * 190, f"https://x.com/u{i}/status/{i}") for i in range(4)]
    desc = cards.item_card(_item(takes, body="Body. " * 600))["description"]
    assert len(desc) <= cards.DESCRIPTION_LIMIT and "Body." in desc
    assert "> **@lab**" in desc and "@u3" not in desc
