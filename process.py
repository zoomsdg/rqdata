import os
import re
import glob
from datetime import datetime
from dateutil.relativedelta import relativedelta


def get_contract_files(folder='./10min'):
    """搜索文件夹下的 .csv 合约文件，按合约时间升序排列。

    返回:
        sorted_names: 按合约时间升序的合约名列表，如 ['JM1609', 'JM1610', ...]
        date_dict:    {合约名: [前3个月时间, 前1个月时间]}，如
                      {'JM2209': ['20220601', '20220801'], ...}
    """
    pattern = re.compile(r'^([A-Za-z]+)(\d{4})')
    items = []  # (datetime, name, filepath)

    for filepath in glob.glob(os.path.join(folder, '*.csv')):
        filename = os.path.basename(filepath)
        m = pattern.match(filename)
        if not m:
            continue
        symbol, yymm = m.group(1), m.group(2)
        year = 2000 + int(yymm[:2])
        month = int(yymm[2:])
        if not 1 <= month <= 12:
            continue
        contract_dt = datetime(year, month, 1)
        items.append((contract_dt, symbol + yymm, filepath))

    items.sort(key=lambda x: x[0])

    sorted_names = [name for _, name, _ in items]
    date_dict = {}
    for contract_dt, name, _ in items:
        d3 = (contract_dt - relativedelta(months=3)).strftime('%Y%m%d')
        d1 = (contract_dt - relativedelta(months=1)).strftime('%Y%m%d')
        date_dict[name] = [d3, d1]

    return sorted_names, date_dict


if __name__ == '__main__':
    names, dates = get_contract_files('./10min')
    print(names)
    for k, v in dates.items():
        print(k, v)
