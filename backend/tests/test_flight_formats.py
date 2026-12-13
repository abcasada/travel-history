"""scratch"""
import io
import pytest
from tests.flight_data import FIXTURES, load_reference
from travel.flights import formats

pytestmark = pytest.mark.django_db

def test_scratch():
    load_reference()
    for kind, name in (("myflightradar24", "mfr24_synthetic.csv"), ("flighty", "flighty_synthetic.csv")):
        parsed = formats.read(kind, io.StringIO((FIXTURES / name).read_text()))
        for r in parsed.rows:
            print(kind, r.row_number, r.values["date"], r.values["from"], r.values["to"], r.values["airline"], r.values["flight_number"], r.values["dep_time"], r.values["arr_time"], r.values["arr_date"], r.values["cabin_class"], r.values["seat_type"], r.values["purpose"], "|", [(p.field, p.reason) for p in r.problems], [(w.field, w.detail[:60]) for w in r.warnings], r.fields["origin_airport"] and r.fields["origin_airport"].ident, r.fields["destination_airport"] and r.fields["destination_airport"].ident)
        print(parsed.skipped)
