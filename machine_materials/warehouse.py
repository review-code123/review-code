from farm_inputs.farm_resources_config import WAREHOUSE_INVENTORY_CONFIG

class MaterialWarehouse:
    def __init__(self):
        config = WAREHOUSE_INVENTORY_CONFIG

        self.fertilizers = config['fertilizers'].copy()

        self.pesticides = config['pesticides'].copy()

        self.seeds = config['seeds']

    def get_fertilizer_stock(self, fertilizer_type):
        return self.fertilizers.get(fertilizer_type, 0.0)

    def get_pesticide_stock(self, pesticide_type):
        return self.pesticides.get(pesticide_type, 0)

    def get_seed_stock(self):
        return self.seeds

    def consume_fertilizer(self, fertilizer_type, amount):
        global missing_materials_summary

        if fertilizer_type in self.fertilizers:
            if fertilizer_type not in missing_materials_summary['fertilizers']:
                missing_materials_summary['fertilizers'][fertilizer_type] = {'needed': 0.0, 'shortage': 0.0}

            missing_materials_summary['fertilizers'][fertilizer_type]['needed'] += amount

            if self.fertilizers[fertilizer_type] >= amount:
                self.fertilizers[fertilizer_type] -= amount
                return True
            else:
                shortage = amount - self.fertilizers[fertilizer_type]

                missing_materials_summary['fertilizers'][fertilizer_type]['shortage'] += shortage

                print(f"警告: {fertilizer_type}库存不足！当前库存：{self.fertilizers[fertilizer_type]:.2f}公斤，需要：{amount}公斤")

                self.fertilizers[fertilizer_type] = 0
                return False
        else:
            print(f"错误: 未知的肥料类型 {fertilizer_type}")
            return False

    def consume_pesticide(self, pesticide_type, amount):
        if pesticide_type in self.pesticides:
            if self.pesticides[pesticide_type] >= amount:
                self.pesticides[pesticide_type] -= amount
                return True
            else:
                print(f"警告: {pesticide_type}库存不足！当前库存：{self.pesticides[pesticide_type]}瓶，需要：{amount}瓶")
                return False
        else:
            print(f"错误: 未知的农药类型 {pesticide_type}")
            return False

    def consume_seeds(self, amount):
        if self.seeds >= amount:
            self.seeds -= amount
            return True
        else:
            print(f"警告: 种子库存不足！当前库存：{self.seeds:.2f}克，需要：{amount:.2f}克")
            return False

    def restore_fertilizer(self, fertilizer_type, amount):
        if fertilizer_type in self.fertilizers:
            self.fertilizers[fertilizer_type] += amount

        else:
            print(f"错误: 未知的肥料类型 {fertilizer_type}")

    def restore_pesticide(self, pesticide_type, amount):
        if pesticide_type in self.pesticides:
            self.pesticides[pesticide_type] += amount

        else:
            print(f"错误: 未知的农药类型 {pesticide_type}")

    def restore_seeds(self, amount):
        self.seeds += amount

    def replenish_fertilizer(self, fertilizer_type, amount):
        if fertilizer_type in self.fertilizers:
            self.fertilizers[fertilizer_type] += amount
            print(f"{fertilizer_type}补充{amount:.2f}公斤，当前库存：{self.fertilizers[fertilizer_type]:.2f}公斤")
        else:
            print(f"错误: 未知的肥料类型 {fertilizer_type}")

    def replenish_pesticide(self, pesticide_type, amount):
        if pesticide_type in self.pesticides:
            self.pesticides[pesticide_type] += amount
            print(f"{pesticide_type}补充{amount}瓶，当前库存：{self.pesticides[pesticide_type]}瓶")
        else:
            print(f"错误: 未知的农药类型 {pesticide_type}")

    def replenish_seeds(self, amount):
        self.seeds += amount
        print(f"种子补充{amount:.2f}克，当前库存：{self.seeds:.2f}克")

    def print_inventory(self, show_seeds=True, show_pesticides=False):
        print("肥料库存：")
        for fertilizer, stock in self.fertilizers.items():
            print(f"{fertilizer}: {stock:.2f}公斤")

        if show_pesticides:
            print("农药库存：")
            for pesticide, stock in self.pesticides.items():
                print(f"{pesticide}: {stock}瓶")

        if show_seeds:
            print(f"种子库存：")
            print(f"种子: {self.seeds:.2f}克")

    def check_sufficient_materials(self, fertilizer_needs=None, pesticide_needs=None, seed_needs=None):
        sufficient = True

        if fertilizer_needs:
            for fertilizer, needed in fertilizer_needs.items():
                if self.fertilizers.get(fertilizer, 0) < needed:
                    print(f"物料不足: 根据肥料需求模型 {fertilizer}需要{needed:.2f}公斤，当前库存{self.fertilizers.get(fertilizer, 0):.2f}公斤")
                    sufficient = False

        if pesticide_needs:
            for pesticide, needed in pesticide_needs.items():
                if self.pesticides.get(pesticide, 0) < needed:
                    print(f"物料不足: 根据农药需求模型 {pesticide}需要{needed:.2f}瓶，当前库存{self.pesticides.get(pesticide, 0)}瓶")
                    sufficient = False

        if seed_needs is not None:
            if self.seeds < seed_needs:
                print(f"物料不足: 根据种子需求模型 种子需要{seed_needs:.2f}克，当前库存{self.seeds:.2f}克")
                sufficient = False

        return sufficient

missing_materials_summary = {
    'fertilizers': {},
    'seeds': {'needed': 0.0, 'shortage': 0.0}
}


initial_inventory_state = {}


warehouse = MaterialWarehouse()


def get_warehouse():
    return warehouse

def save_initial_inventory():
    global initial_inventory_state, warehouse
    initial_inventory_state = {
        'nitrogen_fertilizer': warehouse.get_fertilizer_stock('氮肥'),
        'phosphorus_fertilizer': warehouse.get_fertilizer_stock('磷肥'),
        'potassium_fertilizer': warehouse.get_fertilizer_stock('钾肥'),
        'seeds': warehouse.get_seed_stock(),
        'pesticides': warehouse.pesticides.copy()
    }

def print_initial_inventory(show_seeds=True, show_pesticides=False):
    global initial_inventory_state
    if not initial_inventory_state:
        print("初始库存状态未保存")
        return

    print("肥料库存：")
    print(f"氮肥: {initial_inventory_state['nitrogen_fertilizer']:.2f}公斤")
    print(f"磷肥: {initial_inventory_state['phosphorus_fertilizer']:.2f}公斤")
    print(f"钾肥: {initial_inventory_state['potassium_fertilizer']:.2f}公斤")

    if show_pesticides:
        print("农药库存：")
        for pesticide_name, amount in initial_inventory_state['pesticides'].items():
            print(f"{pesticide_name}: {amount}瓶")

    if show_seeds:
        print("种子库存：")
        print(f"种子: {initial_inventory_state['seeds']:.2f}克")

def calculate_fertilizer_consumption(plot_area, lacking_fertilizers, plot_id=None):
    if plot_id is not None and plot_id in WAREHOUSE_INVENTORY_CONFIG['consumption_rates']['plot_fertilizer_rates']:
        fertilizer_rate = WAREHOUSE_INVENTORY_CONFIG['consumption_rates']['plot_fertilizer_rates'][plot_id]
    else:
        fertilizer_rate = WAREHOUSE_INVENTORY_CONFIG['consumption_rates']['fertilizer_rates']

    consumption = {}
    for fertilizer in lacking_fertilizers:
        if fertilizer in fertilizer_rate:
            consumption[fertilizer] = plot_area * fertilizer_rate[fertilizer]

    return consumption

def _normalize_seed_name(seed_name):
    name = str(seed_name or '').strip()
    for suffix in ('种子', '籽', '种'):
        if name.endswith(suffix):
            return name[:-len(suffix)].strip()
    return name

def _get_seed_rate(seed_rates, crop_name='白萝卜'):
    if not seed_rates:
        return 20.0

    if crop_name in seed_rates:
        return seed_rates[crop_name]

    crop_seed_name = f'{crop_name}种子'
    if crop_seed_name in seed_rates:
        return seed_rates[crop_seed_name]

    normalized_crop_name = _normalize_seed_name(crop_name)
    for seed_name, rate in seed_rates.items():
        if _normalize_seed_name(seed_name) == normalized_crop_name:
            return rate

    if len(seed_rates) == 1:
        return next(iter(seed_rates.values()))

    return 20.0

def calculate_seed_consumption(plot_area, crop_name='白萝卜'):
    seed_rates = WAREHOUSE_INVENTORY_CONFIG['consumption_rates']['seed_rates']

    seed_rate = _get_seed_rate(seed_rates, crop_name)
    return plot_area * seed_rate

def calculate_pesticide_consumption(plot_area, disease_type):
    from farm_inputs.farm_resources_config import get_pesticide_for_disease

    pesticide_rates = WAREHOUSE_INVENTORY_CONFIG['consumption_rates']['pesticide_rates']

    pesticide_type = get_pesticide_for_disease(disease_type)

    if pesticide_type:
        pesticide_rate = pesticide_rates.get(pesticide_type, 2.0)
        return {pesticide_type: plot_area * pesticide_rate}
    else:
        return {}
