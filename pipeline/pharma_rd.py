"""R&D headcount for pharma companies that state it in their own filings.

Curated by hand from each company's latest annual report. Only companies whose
filing gives an R&D headcount are listed; the rest publish a total only.
Keyed by the company name used in fetch_pharma_parents.py.
"""
RD = {
    "Novartis": {"rd": 20015, "year": 2025, "form": "20-F",
                 "url": "https://www.novartis.com/sites/novartis_com/files/novartis-20-f-2025.pdf",
                 "note": "full-time equivalents; includes regulatory, medical affairs and clinical operations"},
    "Merck & Co. (MSD)": {"rd": 24700, "year": 2025, "form": "10-K",
                          "url": "https://www.merck.com/wp-content/uploads/sites/124/2026/02/MRK-12.31.2025-10K-FINAL.pdf",
                          "note": "\"approximately 24,700 people were employed in the Company's research activities\""},
    "GSK": {"rd": 12878, "year": 2025, "form": "annual report",
            "url": "https://www.gsk.com/media/immdjzop/financial-statements-2025.pdf",
            "note": "average for the year"},
    "Eli Lilly": {"rd": 12000, "year": 2025, "form": "10-K",
                  "url": "https://www.sec.gov/Archives/edgar/data/59478/000005947826000013/lly-20251231.htm",
                  "note": "\"approximately 12,000 people engaged in research and development activities\""},
    "Sanofi": {"rd": 9274, "year": 2025, "form": "sustainability statement",
               "url": "https://www.sanofi.com/assets/dotcom/content-app/publications/esg-reports/sanofi-sustainability-statement-2025.pdf",
               "note": "12.4% of staff"},
    "Novo Nordisk": {"rd": 10000, "year": 2025, "form": "20-F",
                     "url": "https://annualreport.novonordisk.com/2025/_assets/downloads/novo-nordisk-form-20-f-2025.pdf",
                     "note": "\"more than 10,000 employees\""},
    "Regeneron": {"rd": 4865, "year": 2025, "form": "10-K",
                  "url": "https://fortune.com/company-assets/868/quartr/annual-report-10-k-3caac-2026-02-04-02-45-09.pdf",
                  "note": "2,591 research and preclinical + 2,274 clinical development and regulatory"},
}
