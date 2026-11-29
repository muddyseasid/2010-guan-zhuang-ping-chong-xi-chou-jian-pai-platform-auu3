from dataclasses import replace
from glass_rinse.settings import SPEC
from glass_rinse.bottle_samples.allocation import choose
from glass_rinse.bottle_samples.business import evaluate
from glass_rinse.bottle_samples.service import Candidate


def candidate(ticket, group, score, units=1, route='普通', held=None, raw=(0,0,0,0), zone=None):
    return Candidate(ticket, group, zone or SPEC['zones'][0], .5, raw, score, units, route, held, None)


def test_field_rule_with_known_readings(bench):
    record = bench.split.pending[0]
    assert evaluate(replace(record,readings=(2,50,80,10)),(.2,.2,.8,.1),.95,.46,0)[3] == '换线尚未稳定'


def test_domain_allocation_with_exact_expected_tasks():
    rows = [candidate('a','g',4),candidate('b','g',3),candidate('c','h',2)]
    assert choose(rows, 2) == {'a':1,'c':1}
    assert choose(list(reversed(rows)), 2) == {'a':1,'c':1}
