from matching.feedback import adjustments


def test_feedback_uses_distinct_decisions_and_bounds_changes():
    reviews = [
        ("Python tutor", "Retail role", "applied"),
        ("Python developer", "", "applied"),
        ("Python engineer", "", "applied"),
        ("Retail", "", "dismissed"),
        ("Retail assistant", "", "dismissed"),
        ("Retail", "", "dismissed"),
        ("Java", "", "saved"),
    ]
    assert adjustments(reviews, ("python", "retail", "java")) == {"python": 2, "retail": -2}
