import json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_data as f

# Shapes copied from live responses observed on 2026-12-01 (Taipei).
dg = {"data":{"dataSets":[{"series":{"0":{"observations":{"0":[110.22],"1":[110.91],"9":[112.9],"10":[0],"11":[0]}}}}],
      "structure":{"dimensions":{"observation":[{"values":[{"id":f"2026-M{i}"} for i in range(1,13)]}]}}}}
assert f.parse_dgbas(dg) == [["2026-01",110.22],["2026-02",110.91],["2026-10",112.9]], f.parse_dgbas(dg)

cbc = {"data":{"dataSets":[["2026M09","31.79","31.89","31.852","31.716","7.75"],["2026M10","32.45","32.55","32.478","-","7.75"]],
       "structure":{"Table1":[{"data":"Buy"},{"data":"Sell"},{"data":"Close"},{"data":"Avg"},{"data":"LC"}]}}}
assert f.parse_cbc(cbc,"Close") == [["2026-09",31.852],["2026-10",32.478]]
assert f.parse_cbc(cbc,"Avg") == [["2026-09",31.716]]
assert f.norm_period("20261030") == "2026-10-30" and f.norm_period("2026-Q3") == "2026-Q3"

# yoy matches DGBAS-published retail +5.15% for Oct 2026 (440148 vs 418573)
assert f.yoy([["2025-10",418573],["2026-10",440148]],12) == [["2026-10",5.15]]
# missing base month -> no value, not a shifted comparison
assert f.yoy([["2025-09",1],["2026-10",2]],12) == []
print("all parser tests passed")

# month-end rate in force from change dates (CBC EG28D01en style)
chg = [["2023-03-24",1.875],["2024-03-22",2.0]]
assert f.month_end_rate(chg, ["2023-02","2023-03","2024-02","2024-03","2024-04"]) == [["2023-03",1.875],["2024-02",1.875],["2024-03",2.0],["2024-04",2.0]]
print("month-end rate test passed")

# CBC website daily closing-rate table (HTML observed 2026-12-01)
html = '''<tr>
                    <td data-th="Date"><span>2026/11/30</span></td>
                    <td data-th="NTD/USD"><span>32.946</span></td>
                  </tr>
                  <tr>
                    <td data-th="Date"><span>2026/11/27</span></td>
                    <td data-th="NTD/USD"><span>32.935</span></td>'''
assert f.parse_cbc_fx_page(html) == [["2026-11-27",32.935],["2026-11-30",32.946]]
print("CBC website parser test passed")
