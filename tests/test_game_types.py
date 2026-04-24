from imposter import game


def test_phase_enum_values():
    assert game.Phase.LOBBY.value == "lobby"
    assert game.Phase.ANSWERING.value == "answering"
    assert game.Phase.REVEAL.value == "reveal"
    assert game.Phase.DISCUSSING.value == "discussing"
    assert game.Phase.VOTING.value == "voting"
    assert game.Phase.FINAL_REVEAL.value == "final_reveal"
    assert game.Phase.GAME_OVER.value == "game_over"


def test_events_are_dataclasses():
    from dataclasses import is_dataclass

    assert is_dataclass(game.AskPlayer)
    assert is_dataclass(game.BroadcastReveal)
    assert is_dataclass(game.BroadcastFinal)


def test_ask_player_event_construction():
    ev = game.AskPlayer(room_id="r1", user_id=42, text="Round 1: ...")
    assert ev.room_id == "r1"
    assert ev.user_id == 42
