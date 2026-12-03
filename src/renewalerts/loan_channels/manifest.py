from collections import defaultdict

from .contracts import Listing
from ..primitives import Problem, fingerprint, integer, key, real, text, vector, words


from dataclasses import dataclass

@dataclass(frozen=True)
class LoanChannelsAttributes:
    arm: str
    basis_points: int
    age_band: str
    campaign: str
    min_events: int
    srm_threshold: float
    horizon: int

    @classmethod
    def read(cls, attributes):
        unknown = sorted(set(attributes) - {'arm', 'basis_points', 'age_band', 'campaign', 'min_events', 'srm_threshold', 'horizon'})
        if unknown:
            raise Problem('UNRECOGNIZED_ATTRIBUTE', unknown[0])
        if 'arm' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'arm')
        arm = text(attributes['arm'], 'arm', 96)
        if arm not in ('standard', 'assist'):
            raise Problem('ATTRIBUTE_OUT_OF_DOMAIN', 'arm')
        if 'basis_points' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'basis_points')
        basis_points = integer(attributes['basis_points'], 'basis_points', 0, 10000)
        if 'age_band' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'age_band')
        age_band = text(attributes['age_band'], 'age_band', 96)
        if 'campaign' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'campaign')
        campaign = text(attributes['campaign'], 'campaign', 96)
        if 'min_events' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'min_events')
        min_events = integer(attributes['min_events'], 'min_events', 1, 10000)
        if 'srm_threshold' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'srm_threshold')
        srm_threshold = real(attributes['srm_threshold'], 'srm_threshold', 0.01, 10000)
        if 'horizon' not in attributes:
            raise Problem('ATTRIBUTE_MISSING', 'horizon')
        horizon = integer(attributes['horizon'], 'horizon', 1, 2592000)
        return cls(
            arm=arm,
            basis_points=basis_points,
            age_band=age_band,
            campaign=campaign,
            min_events=min_events,
            srm_threshold=srm_threshold,
            horizon=horizon,
        )

    def export(self):
        return {
            'arm': self.arm,
            'basis_points': self.basis_points,
            'age_band': self.age_band,
            'campaign': self.campaign,
            'min_events': self.min_events,
            'srm_threshold': self.srm_threshold,
            'horizon': self.horizon,
        }


def renewal_exposure_window(fields):
    if fields['horizon'] < 60 or fields['basis_points'] % 10 != 0:
        raise Problem('UNSTABLE_RENEWAL_ASSIGNMENT')


def validate_fields(fields, schema):
    verified = LoanChannelsAttributes.read(fields).export()
    renewal_exposure_window(verified)
    return verified


def review_rows(stream, policy, market):
    versions = defaultdict(list)
    rejected = []
    for line, raw in enumerate(stream, 1):
        try:
            listing = Listing.read(raw, market)
            row = listing.envelope()
            if not listing.withdraw:
                row['fields'] = validate_fields(listing.fields, policy)
        except Problem as error:
            rejected.append({'line': line, **error.response()})
            continue
        versions[listing.key].append((line, row))
    ordered = []
    for identity, candidate_rows in versions.items():
        winner_line, winner = max(candidate_rows, key=lambda pair: (pair[1]['revision'], -pair[0]))
        same = [(line, value) for line, value in candidate_rows if value['revision'] == winner['revision']]
        conflict = any(value != winner for _,value in same)
        if not conflict:
            ordered.append(winner)
        for row_number, contender in candidate_rows:
            if contender['revision'] < winner['revision']:
                cause = 'OUTDATED_SHIPMENT_RECORD'
            elif conflict:
                cause = 'TOP_REVISION_DISAGREEMENT'
            elif row_number == winner_line:
                continue
            else:
                cause = 'REPEATED_SHIPMENT_LINE'
            rejected.append({'line': row_number, 'error': cause, 'key': identity})
    ordered.sort(key=lambda row: (row['revision'], row['key']))
    return ordered, sorted(rejected, key=lambda issue: issue['line'])
