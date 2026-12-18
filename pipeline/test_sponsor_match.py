"""Checks for the strict trial-sponsor name match in fetch_sources.py.

Run:  python3 test_sponsor_match.py     (no network, standard library only)

Each WRONG pair is a real mis-attribution the older shared-word test let
through: ROR offered the organisation with a score of 0.84-0.98 for that
sponsor name, and one shared word was enough to accept it.
"""
import fetch_sources as F

WRONG = [  # (ClinicalTrials.gov lead sponsor, organisation ROR offered)
    ("Beijing Biotech", "Song Biotechnologies (United States)"),
    ("Shanghai Henlius Biotech", "Shanghai General Motors Company"),
    ("Mabwell (Shanghai) Bioscience Co., Ltd.", "SK bioscience Co., Ltd. (South Korea)"),
    ("Chia Tai Tianqing Pharmaceutical Group Nanjing Shunxin Pharmaceutical Co., Ltd.",
     "Nihon Pharmaceutical Co., Ltd. (Japan)"),
    ("SOTIO Biotech a.s.", "Epibiotech (South Korea)"),
    ("NextPoint Therapeutics, Inc.", "TG Therapeutics, Inc. (United States)"),
    ("M.D. Anderson Cancer Center", "UNC Lineberger Comprehensive Cancer Center"),
    ("West China Hospital", "West Heath Hospital"),
    ("Anhui Provincial Cancer Hospital", "Gansu Provincial Cancer Hospital"),
    ("Anhui Provincial Cancer Hospital", "Anhui Provincial Hospital"),
    ("Biotech Pharmaceutical Co., Ltd.", "DIA Pharmaceutical Co., Ltd. (Japan)"),
    ("Thomas Hope", "Hope Happens for Neurological Disorders"),
    ("Sichuan Cancer Hospital and Research Institute", "Cancer Hospital and Research Institute"),
    ("Shanghai Gynecologic Oncology Group", "Gynecologic Oncology Group"),
]
RIGHT = [
    ("Innovent Biologics (Suzhou) Co. Ltd.", "Innovent Biologics (China)"),
    ("CStone Pharmaceuticals", "CStone Pharmaceuticals (China)"),
    ("Multitude Therapeutics Inc.", "Multitude Therapeutics (United States)"),
    ("Guangdong Provincial People's Hospital", "Guangdong Provincial People's Hospital"),
    ("Singapore National Eye Centre", "Singapore National Eye Center"),
    ("Jules Bordet Institute", "Institut Jules Bordet"),
    ("Inmunotek S.L.", "Inmunotek (Spain)"),
    ("Shenzhen Geno-Immune Medical Institute", "Shenzhen Genoimmune Medical Institute"),
    ("City of Hope Medical Center", "City of Hope"),
    ("West China Hospital", "West China Hospital of Sichuan University"),
    ("Union Hospital, Tongji Medical College, Huazhong University of Science and Technology",
     "Huazhong University of Science and Technology"),
]


def _item(names, score, city=None, country=None, rid="x"):
    return {"score": score, "chosen": False,
            "organization": {"id": rid, "names": [{"value": n, "types": ["alias"]} for n in names],
                             "locations": [{"geonames_details": {"name": city, "country_name": country}}]}}


def main():
    for q, n in WRONG:
        assert F._name_agreement(q, n) == 0, f"should NOT match: {q!r} / {n!r}"
    for q, n in RIGHT:
        assert F._name_agreement(q, n) > 0, f"should match: {q!r} / {n!r}"
    # the organisation's own city in front of the name is not a difference
    assert F._name_agreement("Shanghai Junshi Bioscience Co., Ltd.", "Junshi Biosciences (China)",
                             city={"shanghai"}, country={"china"}) == 3
    assert F._name_agreement("Shanghai Junshi Bioscience Co., Ltd.", "Junshi Biosciences (China)") == 0
    # a wrong candidate with a high score yields no match at all
    assert F._pick_sponsor("Beijing Biotech", [_item(["Song Biotechnologies (United States)"], 0.91)]) is None
    # two organisations share an alias: the one in the city the sponsor names wins
    items = [_item(["First Affiliated Hospital, Sun Yat-sen University", "Zhongshan Hospital"], 1.0,
                   "Guangzhou", "China", "guangzhou"),
             _item(["Zhongshan Hospital"], 1.0, "Shanghai", "China", "shanghai")]
    assert F._pick_sponsor("Shanghai Zhongshan Hospital", items)["organization"]["id"] == "shanghai"
    # an exact name beats a name that is merely contained in the sponsor string
    items = [_item(["National Eye Centre"], 1.0, "Kaduna", "Nigeria", "kaduna"),
             _item(["SNEC", "Singapore National Eye Center"], 0.98, "Singapore", "Singapore", "snec")]
    assert F._pick_sponsor("Singapore National Eye Centre", items)["organization"]["id"] == "snec"
    # same word, different filler: only when ROR itself is confident
    assert F._name_agreement("Precision BioSciences, Inc.", "Precision Biotech") == 2
    assert F._pick_sponsor("Precision BioSciences, Inc.", [_item(["Precision Biotech"], 0.88)]) is None
    # a country stated in the sponsor string must be the organisation's country
    assert F._pick_sponsor("National Cancer Center, China",
                           [_item(["National Cancer Center"], 1.0, "Goyang-si", "South Korea")]) is None
    print(f"ok — {len(WRONG)} wrong pairs rejected, {len(RIGHT)} right pairs kept")


if __name__ == "__main__":
    main()
