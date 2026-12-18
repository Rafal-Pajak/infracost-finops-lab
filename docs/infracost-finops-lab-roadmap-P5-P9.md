# infracost-finops-lab — plan rozwoju P5–P9

**18 grudnia 2026 · Wersja 1.0 · Propozycja do przeglądu architektonicznego**

| Zakres | Informacja |
|---|---|
| Punkt odniesienia | [Commit bae87d6 po PR #52](https://github.com/Rafal-Pajak/infracost-finops-lab/commit/bae87d60a8bc57b24bdef797c8261070ea48f5d9) |
| Poprzedni audyt | [Commit 7dfddcc po PR #49](https://github.com/Rafal-Pajak/infracost-finops-lab/commit/7dfddcc162b023d630bd21343f744eb473cbc274) |
| Cel | Połączyć wycenę zmiany przed wdrożeniem, kontrolę jej zakresu, koszt po wdrożeniu i weryfikację efektu biznesowego. |
| Pierwsza decyzja | Włączyć testy audytowe do CI i uniemożliwić zmianę zasobu o nieustalonym środowisku. |
| Najważniejsza nowa funkcja biznesowa | P7.1 — porównanie estymacji Infracost z kosztem rozliczeniowym tej samej usługi. |
| Proponowane miejsce w repozytorium | `docs/infracost-finops-lab-roadmap-P5-P9.md` |

**Status dokumentu.** Sekcja 1 opisuje sprawdzoną rewizję. Pozostałe sekcje zawierają plan prac, przykładowe kontrakty i warunki odbioru. Identyfikatory P5–P9 są propozycją organizacji prac. Dokument nie zmienia kodu, ustawień ochrony gałęzi ani zasobów chmurowych.

[Weryfikacja](#1-weryfikacja) · [Architektura](#2-architektura) · [Plan prac](#3-plan-prac) · [P5](#4-p5-kontrole-i-dowody) · [P6](#5-p6-ekonomika-ai) · [P7](#6-p7-koszty-i-optymalizacja) · [P8](#7-p8-weryfikacja-oszczędności) · [P9](#8-p9-asystent-mcp) · [Harmonogram](#9-harmonogram) · [Zasady](#10-zasady-inżynierskie)

## 1. Weryfikacja

### Wyniki po trzech poprawkach

| Kontrola | 7dfddcc | bae87d6 |
|---|---:|---:|
| Testy Rego, OPA 1.1.0 | 84/84 | **84/84** |
| Niezależne testy regresyjne | 4/13 | **13/13** |
| [Shift-Left FinOps & Security Gate](https://github.com/Rafal-Pajak/infracost-finops-lab/actions/runs/50184648985) | — | Sukces |
| [Unit Economics Report](https://github.com/Rafal-Pajak/infracost-finops-lab/actions/runs/50184648853) | — | Sukces |

Na rewizji `bae87d6` testy Rego i 13 testów audytowych uruchomiono lokalnie. Wyniki GitHub Actions pochodzą z publicznych przebiegów dla tego SHA. Skrypt `finops_audit_probes.py` pochodził z wcześniejszego audytu. W badanym publicznym drzewie nie było katalogu `tests/audit/`. Lokalny wynik 13/13 nie potwierdza jeszcze, że kolejny PR będzie musiał przejść te testy.

Poprawiono m.in. obsługę niepustej listy zmienionych plików, odrzucanie duplikatów opportunity, kontrolę obecności obu tagów AI, odrzucanie pustego wejścia w `pr_diff`, konwersję kwot do centów oraz odrzucanie stawek tokenów równych NaN lub nieskończoności.

### Otwarte przypadki po rozszerzeniu weryfikacji

| Priorytet | Zachowanie w badanej rewizji | Wymagany wynik | Praca |
|---|---|---|---|
| P0 | [Generator](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/scripts/generate_remediation_pr.py#L178-L194) akceptuje brak rozpoznanego środowiska. | Bez jednoznacznego celu brak wykonywalnego patcha. | P5.1 |
| P0 | [Renderer](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/scripts/render_pr_comment.py#L25-L58) zwraca ALLOW dla `{"allow": false}`, `{"warn": []}` i `{"deny": []}`. | Niekompletna odpowiedź daje ERROR. | P5.1–P5.2 |
| P0 | `data.infracost.allow` i `data.infracost.ai_k8s.allow` zwracają `true` dla `{}`. | Brak wymaganego wejścia daje ERROR. | P5.2 |
| P0 | [Workflow](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/.github/workflows/finops-gate.yml#L100-L159) nie egzekwuje `finops.guardrails.v2027` na planie badanego PR. | Jawny zakres egzekwowania i blokada, gdy brakuje wymaganego planu. | P5.2 |
| P1 | Testy audytowe pozostają poza publicznym CI tej rewizji. | Stała kontrola regresji z wynikiem widocznym na PR. | P5.1 |
| P1 | [Kalkulator](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/examples/ai-k8s-unit-economics/unit_economics_report.py#L395-L436) akceptuje licznik `1.5`. | Surowy licznik jest nieujemnym `int`. | P6.1 |
| P1 | [Raport](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/examples/ai-k8s-unit-economics/unit_economics_report.py#L160-L223) nie prezentuje rozbicia na cztery kategorie. | Oddzielna wycena modelowana i uzgodnienie z kosztem FOCUS. | P6.1 |

**Jak odtworzono problem DEV/PROD.** W kopii [azure/main.tf](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/azure/main.tf#L95-L124) w pamięci przywrócono dawny rozmiar `Standard_D4s_v5`. Dla `OPT-001` generator rozpoznał non-prod, ale zaproponował zmianę `vm-app-prod-01`, ponieważ `tags = local.common_tags` nie zawiera literalnej wartości środowiska w bloku VM. Nie wykonano `terraform apply` ani zapisu do infrastruktury. Warto zachować ten wariant jako stały test obok istniejącej próby z tagiem literalnym.

## 2. Architektura

Docelowo właściciel aplikacji powinien móc przejść od pojedynczego PR do kosztu po wdrożeniu i wyjaśnić różnicę. Zachować identyfikatory rewizji, środowiska, zasobu i okresu rozliczeniowego na każdym etapie.

```mermaid
flowchart TD
    A["Terraform PR"] --> B["Infracost i delta kosztu"]
    A --> C["Plan Terraform i Checkov"]
    B --> D["OPA i walidacja kompletności"]
    C --> D
    D --> E{"Decyzja"}
    E -->|ERROR lub DENY| F["Blokada i raport"]
    E -->|ALLOW lub WARN| G["Wymagany przegląd i wdrożenie"]
    G --> H["Powiązanie wdrożenia z zasobem"]
    H --> I["FOCUS, inwentaryzacja i telemetria"]
    I --> J["Koszt jednostkowy i odchylenia"]
    J --> K["Rejestr rekomendacji"]
    K --> L["MCP tylko do odczytu"]
    L --> M{"Akceptacja planu"}
    M -->|Tak| A
    M -->|Nie| N["Zamknięcie lub korekta"]
    J --> O["Weryfikacja efektu po zmianie"]
```

| Warstwa | Pytanie kontrolne | Oczekiwany dowód |
|---|---|---|
| Shift-Left Engineering | Jak PR zmienia koszt i konfigurację? | Baseline, proposed, delta, dane o kompletności wyceny |
| Governance | Czy oceniono wszystkie wymagane kontrole? | Decyzja dla SHA, statusy zestawów, wyjątki i akceptacje |
| Runtime FinOps | Ile kosztowała jednostka usługi? | Koszty FOCUS i wolumen za porównywalny okres |
| Optimization | Który zasób można zmienić bez pogorszenia usługi? | Dane operacyjne, rekomendacja, prognoza i ryzyko |
| Controlled Remediation | Co zatwierdzono i jaki osiągnięto efekt? | Plan, skrót zmiany, PR, wynik pomiaru po wdrożeniu |

## 3. Plan prac

Wartość w skali 1–10 jest oceną priorytetu. Czas dotyczy małej demonstracji na danych lokalnych. Konfiguracja produkcyjnych integracji, pozyskanie zgód i badania na żywych kontach chmurowych nie mieszczą się w tych szacunkach.

| ID | Przyrost | Wartość | Nakład | Zależność |
|---|---|---:|---:|---|
| P5.1 | Continuous Audit Regression Gate | 10/10 | 2–3 h | Skrypt 13 testów z audytu |
| P5.2 | Unified Policy Decision & Evidence | 10/10 | 4–6 h | P5.1 |
| P5.3 | Policy Exception Management | 10/10 | 4–6 h | P5.2 |
| P6.1 | AI Tokenomics & Cost Attribution | 10/10 | 4–6 h | Dane demonstracyjne AI i `finops_core` |
| P6.2 | AI Budget & Cost Circuit Breaker Simulation | 9/10 | 4–6 h | P6.1 |
| P7.1 | Estimated vs Actual Cost Reconciliation | 10/10 | 6–10 h | Próbka wyceny i mapowanie zasobów |
| P7.2 | Runtime Resource Inventory & Idle Detection | 9/10 | 6–10 h | P7.1 |
| P7.3 | Telemetry-Safe Rightsizing | 10/10 | 6–10 h | P7.2 |
| P8.1 | Realised Savings Verification | 10/10 | 4–8 h | P7.1 i pomiar jakości usługi |
| P9.1 | FinOps Governance MCP Assistant | 9/10 | 4–8 h | Artefakty udostępnianych modułów |

**Łączny nakład orientacyjny to 44–73 godziny.** Każdy przyrost powinien mieć osobny wynik testów. Duże elementy warto rozdzielić na kontrakt danych i właściwą integrację, jeśli nie mieszczą się w pojedynczej sesji.

## 4. P5 Kontrole i dowody

### P5.1 — automatyczna kontrola regresji

**Proponowany PR** — `test(audit): run independent regression probes in CI`

**Pliki.** `tests/audit/finops_audit_probes.py`, `.github/workflows/finops-gate.yml`, `scripts/generate_remediation_pr.py` i `scripts/test_generate_remediation_pr.py`. Testy dotyczące renderera umieścić także w `scripts/test_render_pr_comment.py`.

1. Dodać do repozytorium 13 wcześniejszych testów. Uruchamiać je jawnie po instalacji OPA. Dotychczasowy runner Python wykonuje się wcześniej, a plik `finops_audit_probes.py` nie pasuje do wzorca `test_*.py`.
2. Przygotować osobny status GitHub Actions dla regresji. Zweryfikować wymagalność statusu w regułach ochrony `main`. Samo dodanie kroku do joba nie tworzy osobnego wymaganego statusu.
3. Dla remediation wymagać jednoznacznego adresu Terraform, środowiska oraz dozwolonego atrybutu. Przy braku rozpoznania oznaczyć plan jako zablokowany bez wykonywalnego diffu. Stosować tę samą funkcję kontroli dla CLI i MCP.
4. Dodać nowe przypadki w tym samym PR co odpowiadające im poprawki. Nie wyciszać niepowodzeń przez `continue-on-error` ani usuwanie asercji.

**Komendy po dodaniu skryptu** — uruchamiać z katalogu głównego zaufanego checkoutu z Pythonem 3.12, OPA 1.1.0 i skonfigurowanym Checkov.

```bash
opa test policies/ -v
python3 tests/audit/finops_audit_probes.py -v
REQUIRE_CHECKOV=1 python3 scripts/run_tests.py -v
python3 scripts/check_markdown_links.py
```

**Macierz rozszerzeń regresji**

| Przypadek | Wynik wymagany | Przyrost |
|---|---|---|
| Brak lub nierozpoznane środowisko celu | Blokada, brak patcha | P5.1 |
| `local.common_tags` prowadzi do PROD przy opportunity DEV | Zasób PROD pozostaje bez zmian | P5.1 |
| Dwa zasoby DEV o tym samym SKU bez konkretnego adresu | `AMBIGUOUS_TARGET` | P5.1 |
| Plik zmienił się po zatwierdzeniu planu | `STALE_PLAN` przed zastosowaniem | P5.1 lub osobna integracja wykonawcy |
| `allow=false` bez przyczyny albo samo `warn=[]` | ERROR | P5.2 |
| Pusty Infracost JSON | ERROR | P5.2 |
| Usunięty wymagany zestaw polityk | ERROR | P5.2 |
| Ułamkowa liczba tokenów | `ValueError` | P6.1 |

**Odbiór.** Wszystkie 13 dotychczasowych przypadków oraz dodane testy przechodzą. Kontrolne przywrócenie wadliwego zachowania na lokalnej kopii powoduje niepowodzenie odpowiedniego testu. Raport CI pokazuje liczbę testów, błędów i pominięć.

### P5.2 — jedna decyzja dla komentarza, bramki i audytu

**Proponowany PR** — `feat(policy): validate policy coverage and publish decision evidence`

**Pliki.** `policies/manifest.json`, `policies/finops_ai_hcl_guardrails.rego`, `scripts/validate_policy_results.py`, `scripts/render_pr_comment.py`, odpowiadające im testy i `.github/workflows/finops-gate.yml`.

| Zestaw | Właściwe wejście | Tryb docelowy |
|---|---|---|
| `infracost` | Infracost breakdown | Wymagany dla wycenianych projektów |
| `infracost.ai_k8s` | Infracost breakdown | Wymagany dla ocenianych projektów |
| `infracost.pr_diff` | Wynik `evaluate_pr_diff.py` | Wymagany dla zmian kosztu |
| `finops.guardrails.v2027`, docelowo `finops.terraform.guardrails` | Terraform plan JSON z `change.after` | Wymagany dla objętych kontrolą zmian Terraform |

**Warunek przejściowy.** Dopóki brakuje zaufanego planu dla danej rewizji, raportować faktyczny tryb `TEST_ONLY`. Jeśli manifest wymaga tego zestawu na danym PR, brak planu kończy ocenę wynikiem ERROR. Syntetyczny test nie może być zaliczony jako ocena bieżącego PR. Po zmianie namespace zaktualizować importy, zapytania i `HCL_RULE` w testach.

```json
{
  "schema": "PolicyDecision/v1",
  "commit_sha": "<evaluated-sha>",
  "base_sha": "<base-sha>",
  "workflow_run_id": "<run-id>",
  "evaluation_complete": true,
  "policies_expected": 4,
  "policies_evaluated": 4,
  "policies_skipped": 0,
  "policy_results": {
    "infracost": "ALLOW",
    "infracost.ai_k8s": "ALLOW",
    "infracost.pr_diff": "ALLOW",
    "finops.terraform.guardrails": "DENY"
  },
  "verdict": "DENY",
  "violations": [
    {
      "rule_id": "FINOPS-AI-01",
      "severity": "HIGH",
      "resource": "aws_bedrockagent_agent.example",
      "reason": "Missing AI budget tier"
    }
  ]
}
```

Porównywać identyfikatory zestawów z manifestem, nie tylko ich liczby. Zapisać wersję OPA i skróty danych wejściowych oraz reguł. Publikować zminimalizowany artefakt `policy-evidence.json` także przy blokadzie. Pełnego planu zawierającego dane wrażliwe nie umieszczać w komentarzu ani publicznych artefaktach.

**Kolejność decyzji.** ERROR przy niepełnej lub sprzecznej odpowiedzi, DENY przy naruszeniu, WARN przy samych ostrzeżeniach, ALLOW po pełnej poprawnej ocenie bez zastrzeżeń. Brak lub zły typ wymaganych pól jest błędem kontraktu. Poprawne puste zbiory naruszeń są dopuszczalne w kompletnej odpowiedzi. Niedostępna opcjonalna telemetria skutkuje brakiem rekomendacji, a nie automatycznym zablokowaniem niezwiązanej zmiany.

**Odbiór.** Usunięcie dowolnego wymaganego zestawu lub podstawienie danych innego typu blokuje bramkę. Globalna decyzja, wpis pod PR i dowód audytowy są zgodne. Jedna znana blokada nie może zniknąć z raportu, nawet jeśli inna polityka kończy się błędem.

### P5.3 — wyjątki z terminem ważności

**Proponowany PR** — `feat(governance): validate scoped and expiring policy exceptions`

**Pliki.** `governance/exceptions.json`, `governance/exception-schema.json`, `governance/control-catalog.json`, `policies/exceptions.rego` i testy Rego.

Przykład fikcyjnego odstępstwa na czas migracji.

```json
{
  "exception_id": "EXC-2026-001",
  "policy_id": "FINOPS-EC2-001",
  "resource": "aws_instance.legacy_app",
  "environment": "prod",
  "owner": "application-team",
  "approved_by": "finops-approver",
  "expires_at": "2027-03-31T23:59:59Z",
  "justification": "Temporary migration dependency",
  "ticket": "CHG-12345"
}
```

| Stan | Wpływ na decyzję |
|---|---|
| Aktywny wyjątek i potwierdzona akceptacja | ALLOW z adnotacją o wyjątku, jeśli nie ma innych naruszeń |
| Do wygaśnięcia pozostało mniej niż 14 dni | WARN z datą wygaśnięcia i właścicielem |
| Wyjątek wygasł, brakuje zatwierdzenia lub zakres jest inny | Pierwotne naruszenie nadal daje DENY |
| Niepoprawny rejestr wymagany do oceny | ERROR |

**Odbiór.** Pole `approved_by` jest weryfikowane względem niezależnego źródła zatwierdzeń. Testy używają ustalonego czasu UTC przed terminem, dokładnie w chwili wygaśnięcia i po terminie. Wyjątek nigdy nie wyłącza walidacji wejścia, kontroli środowiska ani wymogu kompletności oceny.

## 5. P6 Ekonomika AI

### P6.1 — koszt modelowany i przypisanie do aplikacji

**Proponowany PR** — `feat(finops): reconcile token cost components with AI effective cost`

**Pliki.** W `examples/ai-k8s-unit-economics/` rozszerzyć `unit_economics_report.py`, `test_unit_economics_report.py` i `unit-economics-summary.md`. Dodać `token-usage-3m.csv` oraz `token-pricing.json`. W `.github/workflows/unit-economics.yml` publikować także osobny CSV tokenomics.

**Punkt odniesienia dla search-ai.** Wyniki obliczono z [próbki kosztowej](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/examples/ai-k8s-unit-economics/sample-ai-k8s-focus-3m.csv) oraz [telemetrii biznesowej](https://github.com/Rafal-Pajak/infracost-finops-lab/blob/bae87d60a8bc57b24bdef797c8261070ea48f5d9/examples/ai-k8s-unit-economics/business-telemetry-3m.csv). To dane demonstracyjne, bez weryfikacji na fakturze.

| Miesiąc | AI EffectiveCost | Wywołania | USD za 1000 wywołań | Tokeny na wywołanie |
|---|---:|---:|---:|---:|
| 2026-10 | 412,80 USD | 120 000 | 3,44 | 2300 |
| 2026-11 | 613,20 USD | 210 000 | 2,92 | 1970 |
| 2026-12 | 849,60 USD | 360 000 | 2,36 | 1590 |

```mermaid
xychart-beta
    title "search-ai — koszt 1000 wywołań w USD"
    x-axis ["Październik", "Listopad", "Grudzień"]
    y-axis "USD" 0 --> 4
    bar [3.44, 2.92, 2.36]
```

Od października do grudnia koszt AI wzrósł o **105,8%**, a liczba wywołań o **200%**. Koszt jednostkowy spadł o **31,4%**, a liczba tokenów na wywołanie o **30,9%**. Do oceny wartości biznesowej potrzebny jest jeszcze pomiar poprawności odpowiedzi lub skutecznego zakończenia procesu.

**Kontrakt obliczeń**

- Zachować oryginalny plik z 13 kolumnami. To laboratoryjny podzbiór FOCUS z założeniem USD. W rzeczywistym eksporcie wymagać potwierdzonej waluty.
- Przechowywać osobno `input`, `cached_input`, `output` i `reasoning`. Ustalić rozłączne liczniki po normalizacji danych dostawcy. Nie rekonstruować czterech kategorii z historycznej sumy dwóch bez telemetrii.
- Używać surowego licznika całkowitego, stawki dziesiętnej za jeden token i `Decimal` przed mnożeniem. Przeliczać `1k_tokens` tylko raz. Konwertować sumę modelowaną na centy przez `finops_core.dollars_to_cents()`.
- `None` oznacza brak pomiaru, `0` potwierdzone zero. Niepełny model nie ma wiarygodnej sumy ani odchylenia. Odrzucać ułamkowe liczniki, wartości logiczne, ujemne, NaN i nieskończoność.
- Łączyć po okresie, domenie, aplikacji, dostawcy i modelu, z właściwą wersją taryfy. Koszt modelowany pokazywać obok kosztu FOCUS. Obliczać `variance = effective_cost − modelled_cost`. Nie dodawać obu kwot do showback.

| KPI | Sposób interpretacji |
|---|---|
| Cost per successful inference | Koszt AI podzielony przez liczbę skutecznych wywołań |
| Cost per business transaction | Koszt uzgodnionego zakresu usługi na ukończoną operację |
| Cached input ratio | Udział tokenów odczytanych z cache w całym wejściu |
| Reasoning cost percentage | Udział kosztu reasoning w kompletnej wycenie |
| Tokens per request | Liczba rozłącznych tokenów na żądanie |
| Cost per application | Koszt przypisany na podstawie zweryfikowanej tożsamości aplikacji |
| Failed inference cost | Koszt potwierdzonych nieudanych wywołań |
| Model substitution savings | Prognozowana różnica przy alternatywnym modelu i porównywalnej jakości |

**Odbiór.** Dla wszystkich domen łącznie `effective_total` w centach pozostaje równy `294006`, `323399` i `372026`. Raport działa także bez nowych plików. Brak danych, zerowy mianownik i niedopasowanie taryfy mają jawny status. CLI oraz import modułu dają spójne wyniki.

### P6.2 — symulator limitu budżetowego AI

**Proponowany PR** — `feat(ai): simulate budget reservations and model fallback`

**Pliki.** Nowy katalog `examples/ai-budget-simulation/` z `budget_policy.json`, `sample-requests.json`, `simulate_budget.py`, `test_simulate_budget.py` i `README.md`.

```mermaid
flowchart TD
    A["Aplikacja"] --> B["API Gateway i identyfikacja klienta"]
    B --> C["Usage plan"]
    C --> D["AI Gateway na ECS"]
    D --> E{"Budżet po rezerwacji kosztu"}
    E -->|Dostępny| F["Model podstawowy"]
    E -->|Próg ograniczenia| G["Zatwierdzony tańszy model"]
    E -->|Brak środków| H["Odmowa lub odroczenie"]
    F --> I["Pomiar i rozliczenie rezerwacji"]
    G --> I
    I --> E
```

| Prognozowane wykorzystanie po rezerwacji | Przykładowe zachowanie symulatora |
|---|---|
| Poniżej 70% | Normalna obsługa |
| Od 70% do poniżej 85% | Wczesne ostrzeżenie |
| Od 85% do poniżej 95% | Rekomendacja optymalizacji |
| Od 95% do poniżej 100% | Przeliczenie rezerwacji dla zatwierdzonego modelu zastępczego, jeśli dopuszcza go aplikacja |
| Od 100% | Blokada lub odroczenie do autoryzowanej zmiany budżetu |

Progi są parametrami demonstracyjnymi. Symulator powinien odrębnie modelować budżet aplikacji, limity liczby żądań, profil inferencji i alokację kosztu. Klucz API służy do identyfikacji użycia w ramach planu. Tożsamość klienta i uprawnienia wymagają osobnej weryfikacji. Nie potrzeba wywołań rzeczywistych modeli.

**Odbiór.** Testy obejmują wartości graniczne, dwa równoczesne żądania konkurujące o pozostałe środki, ponowienie o tym samym ID, anulowanie rezerwacji i rozliczenie po odpowiedzi. Niedopuszczalny model zastępczy nie jest wybierany. Alert budżetowy samodzielnie nie realizuje rezerwacji środków.

## 6. P7 Koszty i optymalizacja

### P7.1 — estymacja a rzeczywisty koszt

**Proponowany PR** — `feat(finops): reconcile Infracost estimates with FOCUS costs`

**Najważniejsze pytanie biznesowe.** Czy odchylenie wynika z błędnej estymacji architekta, innego wolumenu, zmiany taryfy czy nieporównywalnych danych?

```mermaid
flowchart TD
    A["Infracost z zaakceptowanego PR"] --> B["Estymacja dla wdrożenia"]
    B --> C["Mapowanie tożsamości zasobu"]
    D["Inwentaryzacja środowiska"] --> C
    E["Koszty FOCUS"] --> C
    C --> F{"Dane porównywalne?"}
    F -->|Nie| G["UNMATCHED lub INCOMPLETE"]
    F -->|Tak| H["Odchylenie kwotowe i procentowe"]
    H --> I["Analiza przyczyny"]
    I --> J["Korekta założeń kolejnej wyceny"]
```

**Pliki.** Nowy katalog `examples/estimated-vs-actual/` z `estimated-cost.json`, `actual-focus.csv`, `resource-mapping.json`, `reconciliation.py`, `test_reconciliation.py` i `reconciliation-summary.md`.

Mapować SHA i identyfikator wdrożenia na adres Terraform oraz rzeczywisty ResourceId, środowisko i konto lub subskrypcję. Porównywać tę samą walutę, okres działania, jednostki i zakres kosztu. Jawnie pokazać wpływ rabatów, kosztów wspólnych i zmian wolumenu. Dla bazowej wyceny zero raportować kwotę i status `NO_BASELINE` bez sztucznego procentu.

**Ilustracyjny raport** dla pełnego miesiąca. Kwoty nie pochodzą z rzeczywistej faktury. Przykładowy próg analizy to bezwzględne odchylenie co najmniej 20% oraz co najmniej 20 USD.

| Zasób | Estymacja USD | Koszt USD | Różnica USD | Odchylenie | Status |
|---|---:|---:|---:|---:|---|
| EC2 | 150 | 151 | +1 | +0,7% | OK |
| RDS | 240 | 245 | +5 | +2,1% | OK |
| NAT Gateway | 80 | 180 | +100 | +125,0% | INVESTIGATE |
| Bedrock | 300 | 520 | +220 | +73,3% | INVESTIGATE |
| Azure Files | 120 | 115 | −5 | −4,2% | OK |
| **Razem** | **890** | **1211** | **+321** | **+36,1%** | **INVESTIGATE** |

**Odbiór.** Każdy koszt jest policzony najwyżej raz. Brak mapowania, duplikaty, inna waluta i częściowy miesiąc są widoczne w wyniku. Suma porównanych i odłożonych kwot uzgadnia się ze źródłem dla każdej waluty. Każde istotne odchylenie wskazuje właściciela i źródło danych.

### P7.2 — inwentaryzacja i nieużywane zasoby

**Proponowany PR** — `feat(inventory): distinguish idle resources from missing telemetry`

**Pliki.** `examples/runtime-inventory/inventory.json`, `metrics.csv`, `idle_report.py`, `test_idle_report.py` oraz `docs/opportunity-register.md`.

Połączyć koszt, właściciela, wiek zasobu i telemetrię w tym samym oknie. Rozróżnić `ACTIVE`, `IDLE_CANDIDATE`, `INSUFFICIENT_DATA` i `EXEMPT`. Uwzględnić zasoby DR, okresowe zadania oraz minimalną gotowość usługi. Zasób bez danych nie kwalifikuje się do automatycznej likwidacji.

**Odbiór.** Osobne przypadki dla potwierdzonego zerowego użycia, luki w monitoringu, standby i nowego zasobu. Powtórzenie importu nie tworzy duplikatów opportunity. Raport wskazuje właściciela i przedział czasu. Moduł nie wywołuje operacji usuwania.

### P7.3 — bezpieczny rightsizing

**Proponowany PR** — `feat(rightsizing): protect service quality with telemetry checks`

**Pliki.** `examples/runtime-inventory/rightsizing.py`, `test_rightsizing.py`, `rightsizing-policy.json` i raporty w `examples/ai-k8s-unit-economics/`.

Oceniać P95 i P99, pamięć, CPU, throttling, IOPS lub przepustowość odpowiednio do zasobu. Wymagać minimalnego pokrycia pomiarami i okna obejmującego szczyt biznesowy. Rekomendacja `CUT` wymaga potwierdzonego zapasu. Przy pogorszeniu jakości priorytet ma `HEAL`. Przy lukach pomiarowych zwracać `NO_RECOMMENDATION`.

**Odbiór.** Niskie średnie CPU przy wysokim P99 lub throttlingu nie daje propozycji zmniejszenia. Każdy kandydat zawiera prognozę kosztu, ryzyko, właściciela, warunki wycofania i dokładny adres celu. Brak automatycznego `apply`.

## 7. P8 Weryfikacja oszczędności

### P8.1 — oddzielna ewidencja efektu po wdrożeniu

**Proponowany PR** — `feat(savings): verify realised savings against usage and service quality`

**Pliki.** `scripts/verify_realised_savings.py`, `scripts/test_verify_realised_savings.py`, `docs/realised-savings-ledger.json` i `docs/realised-savings-summary.md`. Zachować istniejące `scripts/record_cost_avoidance.py` i `docs/cost-avoidance-ledger.json` jako odrębny proces.

| Kategoria | Moment pomiaru | Dowód |
|---|---|---|
| Estimated savings | Przed zmianą | Model rekomendacji i założenia |
| Cost avoidance | Przed wdrożeniem | Powiązane rewizje tego samego PR, pierwotna i poprawiona wycena oraz zweryfikowane decyzje |
| Realised savings | Po wdrożeniu | Porównywalny okres, koszt rozliczeniowy, wolumen oraz jakość usługi |

**Przykład normalizacji.** Przed zmianą milion transakcji kosztował 1000 USD. Po zmianie 1,2 mln transakcji kosztowało 1080 USD. Przy liniowym koszcie bazowym oczekiwany koszt dla nowego wolumenu wynosi 1200 USD. Różnica względem modelu to 120 USD, a rachunek wzrósł o 80 USD. Raport pokazuje obie wartości. Do weryfikacji potrzeba potwierdzenia porównywalności taryf, kosztów stałych i jakości usługi oraz związku wyniku z wdrożeniem.

**Odbiór.** Ewidencja łączy opportunity, rewizję PR, wdrożenie i okresy pomiarowe. Brak danych lub pogorszenie uzgodnionych SLO wyklucza status `VERIFIED`. Wynik ujemny pozostaje widoczny. Ten sam zasób i okres nie mogą zwiększyć wyniku dwukrotnie. Unikniętych wydatków nie dodaje się do uzyskanych oszczędności.

## 8. P9 Asystent MCP

### P9.1 — odczyt wyników i dowodów

**Proponowany PR** — `feat(mcp): expose read-only policy and financial evidence`

**Pliki.** `tools/finops_readonly.py`, `tools/finops_mcp_server.py`, `scripts/test_finops_mcp_server.py` i dokumentacja kontraktów. Zacząć od dwóch narzędzi dla dostępnych artefaktów. Pozostałe dodawać po wdrożeniu właściwych modułów.

| Narzędzie | Pytanie użytkownika | Źródło |
|---|---|---|
| `get_policy_decision(pr_id)` | Dlaczego PR został zablokowany? | P5.2 |
| `get_policy_coverage()` | Które polityki faktycznie wykonano? | P5.2 |
| `get_expiring_exceptions(days)` | Które odstępstwa wymagają odnowienia? | P5.3 |
| `get_ai_unit_economics(domain)` | Ile kosztuje 1000 wywołań AI? | P6.1 |
| `get_cost_variance(resource_id)` | Jakie odchylenie wymaga wyjaśnienia? | P7.1 |
| `get_idle_resources()` | Które zasoby są kandydatami do przeglądu? | P7.2 |
| `get_control_evidence(control_id)` | Jakie są dowody wykonania kontroli? | P5.2 i P5.3 |
| `get_realised_savings(period)` | Które oszczędności zweryfikowano? | P8.1 |

**Odbiór.** Każde narzędzie odczytuje wyłącznie dozwolone artefakty lokalne i podaje ich źródło, SHA, okres, aktualność oraz kompletność. Brak artefaktu ma jawny status. Testy obejmują nieprawidłowe identyfikatory, symlinki, przeterminowany artefakt i brak skutków ubocznych. Serwer zachowuje `read_only: true` i `auto_merge: false`. Przed PR obowiązuje `approve_plan_before_pr`, a przed merge `human_approve_merge`. Uprawnienia zewnętrznego klienta i ochrona gałęzi egzekwują te warunki poza modelem.

## 9. Harmonogram

| Tydzień | Zakres | Demonstracja kończąca etap |
|---|---|---|
| 1 | P5.1 i najpilniejsze poprawki P0 | Próba DEV → PROD zatrzymuje się przed generowaniem patcha. Regresja powoduje czerwony wynik CI. |
| 2 | P5.2 | Usunięcie wymaganego zestawu daje ERROR, a komentarz i artefakt pokazują ten sam wynik. |
| 3 | P5.3 | Wygasły wyjątek przestaje zwalniać z kontroli. |
| 4 | P6.1 | Raport prezentuje cztery komponenty i zachowuje sumy showback. |
| 5 | P6.2 | Dwa żądania nie mogą zarezerwować tych samych środków. |
| 6 | P7.1 | Raport wyjaśnia odchylenia NAT Gateway i Bedrock oraz wskazuje brak mapowania. |
| 7 | P7.2 i P7.3 | Brak telemetrii i throttling powstrzymują nieuzasadnioną redukcję. |
| 8 | P8.1 i początek P9.1 | Zweryfikowany wynik w rejestrze i odczyt decyzji przez MCP. |

Największe obciążenie przypada na tydzień 7. Przy ograniczonym czasie przesunąć P7.3 lub rozszerzenie MCP, zachowując testy kontroli P0. Na demonstrację wystarczą lokalne dane przykładowe z jawnym statusem. Połączenie z rzeczywistym billingiem stanowi osobny etap.

## 10. Zasady inżynierskie

Poniższe sześć zasad można przenieść do `docs/engineering-principles.md` i powiązać z `CONTRIBUTING.md`.

1. **Każde ustalenie audytowe otrzymuje test regresyjny.** Test ma odtworzyć usterkę przed poprawką i chronić właściwy punkt wejścia po jej wdrożeniu.
2. **AI proponuje, a kontrolę wykonuje niezależny mechanizm.** OPA i deterministyczne testy oceniają zmianę. Człowiek akceptuje plan i merge zgodnie z uprawnieniami.
3. **Brak wymaganego dowodu blokuje decyzję.** Brakujące wejście, niepełna odpowiedź lub pominięta obowiązkowa polityka nie mogą doprowadzić do ALLOW.
4. **Precyzja finansowa wynika ze wspólnego kontraktu.** Waluta, jednostka, etap zaokrąglenia, rozróżnienie braku i zera oraz zasady obsługi NaN i nieskończoności są jawne i testowane.
5. **Zakres zmiany musi być jednoznaczny.** Rekomendacja wiąże zasób, środowisko, atrybut i rewizję. Niepewność zatrzymuje wykonanie.
6. **Każda optymalizacja wymaga mierzalnego efektu.** Oszczędność można zweryfikować po wdrożeniu, gdy rachunek i telemetria potwierdzają wynik przy zachowaniu wymaganej jakości, bezpieczeństwa i odporności usługi.

### Propozycja nagłówka README po wdrożeniu kluczowych modułów

> **Multi-Cloud FinOps Engineering & Continuous Governance Platform**
>
> An open-source reference architecture demonstrating deterministic Shift-Left FinOps, Policy as Code, AI unit economics, cloud cost reconciliation, controlled remediation and auditable governance across AWS, Azure and GCP.

Do czasu wdrożenia pozostawić nazwę `infracost-finops-lab`. W macierzy funkcji rozdzielać możliwości wdrożone, demonstracje na danych przykładowych i prace planowane. Materiał dowodowy wspiera przeglądy DORA i NIS2. Ocena zgodności organizacji wymaga odrębnej weryfikacji.

### Lista odbiorowa każdego PR

- [ ] Opisano problem, zakres i ryzyko zmiany oraz sposób jej wycofania.
- [ ] Test negatywny odtwarza dotychczasowe zachowanie, a test pozytywny potwierdza prawidłowy przebieg.
- [ ] Zachowano wcześniejsze testy i ujawniono wszystkie pominięcia.
- [ ] Wskazano SHA, rodzaj danych, źródło wyników i status kompletności.
- [ ] Nie opublikowano planów z danymi wrażliwymi ani sekretów.
- [ ] Dokumentacja odróżnia wyniki pomiarów od prognoz i symulacji.
- [ ] Wymagane kontrole zakończyły się pozytywnie dla ocenianej rewizji.
