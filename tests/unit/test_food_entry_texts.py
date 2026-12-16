from nexus.application.food_entry import AI_OFF


def test_ai_off_points_to_settings_then_health_data() -> None:
    # The switch lives in Settings, Health data, and is worded "Lets Nexus's AI provider ...".
    assert "Settings, then Health data" in AI_OFF
    assert "lets Nexus's AI provider" in AI_OFF
    assert "Privacy" not in AI_OFF
