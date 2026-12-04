import pytest
from PyQt6.QtWidgets import QApplication

import core
import welcome


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def make(app, monkeypatch, installed=True):
    import local_stt
    monkeypatch.setattr(local_stt, "model_installed", lambda model="": installed)
    saved = []
    dlg = welcome.WelcomeDialog(dict(core.DEFAULT_CONFIG), saved.append)
    return dlg, [], saved


def test_offline_chooses_the_local_recognizer(app, monkeypatch):
    dlg, linked, saved = make(app, monkeypatch)
    assert dlg.r_local.isChecked()
    dlg.next_btn.click()
    # In English the offline model is Parakeet v3 (English, Polish …); in German the German one.
    assert saved == [{"provider": "parakeet_local", "model": "parakeet-tdt-0.6b-v3-int8"}]
    import i18n
    try:
        i18n.set_language("de")
        assert welcome.local_model() == core.PROVIDERS["parakeet_local"]["default_model"]
    finally:
        i18n.set_language("en")
    assert linked == [] and dlg.pages.currentIndex() == 1


def test_set_it_up_myself_closes_at_once(app, monkeypatch):
    dlg, linked, saved = make(app, monkeypatch)
    dlg.r_advanced.setChecked(True)
    dlg.next_btn.click()
    assert dlg.choice == welcome.USE_ADVANCED and dlg.result() == welcome.QDialog.DialogCode.Accepted
    assert linked == saved == []
