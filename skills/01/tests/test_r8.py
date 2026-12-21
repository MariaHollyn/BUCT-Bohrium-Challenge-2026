"""Additional checks using small synthetic inputs."""
import sys, unittest, tempfile, json, csv, shutil, os, math
from pathlib import Path
sys.dont_write_bytecode = True
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))

import clean_engine as e

class UnitPairs(unittest.TestCase):
    def clean(self, text, **options):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            (d/'a.csv').write_bytes(('id,x,u\n'+text).encode())
            (d/'dest').mkdir()
            cr=dict(column='x',role='numeric_metric',unit_column='u',target_unit='W',
                     unit_aliases={'watt':'W'},unit_conversions={'W':1,'mW':'.001','MW':1000000})
            cr.update(options)
            audit=[]
            e._execute_table_cleaning(d,d/'dest',dict(table_rel='a.csv',output_name='b.csv',
                                       column_rules=[cr]),audit)
            with (d/'dest'/'b.csv').open(encoding='utf-8-sig',newline='') as f:
                return list(csv.DictReader(f)), audit

    def test_missing_scale_and_state(self):
        rows,audit=self.clean('01,ND,watt\n02,<LOD,mW\n03,ND,MW\n04,ND,\n')
        self.assertEqual([r['u'] for r in rows],['W','mW','MW',''])
        self.assertTrue(all(not r['x'] for r in rows))
        self.assertEqual([r['x_status'] for r in rows],['not_detected','below_LOD','not_detected','not_detected'])
        self.assertEqual([r['raw_value'] for r in audit if r['fault_type']=='paired_unit_label'],['watt'])

    def test_preserve_source(self):
        rows,_=self.clean('04,ND,watt\n',preserve_raw_unit_column=True)
        self.assertEqual(rows[0]['u'],'watt')

    def test_conflicting_alias_does_not_rescale(self):
        rows,_=self.clean('01,12,mW\n02,2,MW\n03,ND,mW\n',unit_aliases={'mW':'MW'})
        self.assertAlmostEqual(float(rows[0]['x']),.012)
        self.assertEqual(float(rows[1]['x']),2000000)
        self.assertEqual(rows[2]['u'],'mW')

    def test_mapped_suffix_accepts_same_alias(self):
        rows,_=self.clean('A,3 W,watt\nB,0,watt\n')
        self.assertEqual([(v['x'],v['u']) for v in rows],[('3','W'),('0','W')])

    def test_censored_temperature_keeps_original_scale(self):
        rows,_=self.clean('01,ND,degC\n02,0,degC\n',target_unit='K',unit_conversions={'degC':dict(factor=1,offset='273.15')})
        self.assertEqual([(x['x'],x['u']) for x in rows],[('','degC'),('273.15','K')])

    def test_kept_row_cannot_mask_discarded_measurement(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)
            (d/'t.csv').write_bytes(b'id,x\n003,5\n003,6\n004,12\n004,ND\n005,1\n005,1\n')
            (d/'out').mkdir()
            for pref in ('first','last'):
                audit=[]
                summary=e._execute_table_cleaning(d,d/'out',dict(table_rel='t.csv',
                    primary_key_columns=['id'],column_rename_map={'id':'ID','x':'reading'},
                    column_rules=[dict(column='x',role='numeric_metric')],
                    dedup_policy=dict(enabled=True,keep=pref)),audit)
                trace=[x for x in audit if x['action']=='field_reconciled_keep_'+pref]
                self.assertEqual([(x['raw_value'],x['cleaned_value']) for x in trace if x['row_key']=='003'],
                                 [('6','5')] if pref=='first' else [('5','6')])
                self.assertTrue(any(x['column']=='reading_status' and x['row_key']=='004' for x in trace))
                self.assertEqual([x['row_key'] for x in audit if x['fault_type']=='exact_duplicate'],['005'])
                self.assertEqual(summary['dedup_removed'],3)
                self.assertTrue(summary['row_accounting_exact'])
