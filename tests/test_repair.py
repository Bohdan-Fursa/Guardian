from guardian.repair import restore_guards


def test_restore_entry_guard_preserves_new_return():
    old = 'def f(x):\n    if x < 0:\n        raise ValueError("bad")\n    y = x + 1\n    return y\n'
    new = "def f(x):\n    y = x + 1\n    return y * 2\n"
    assert restore_guards(old, new) == new.replace(
        "    y =", '    if x < 0:\n        raise ValueError("bad")\n    y ='
    )


def test_refuses_changed_anchor():
    old = "def f(x):\n    assert x > 0\n    return x\n"
    new = "def f(x):\n    return x + 1\n"
    assert restore_guards(old, new) == new


def test_refuses_modified_guard():
    old = "def f(x):\n    assert x > 0\n    return x\n"
    new = "def f(x):\n    assert x >= 0\n    return x\n"
    assert restore_guards(old, new) == new


def test_cart_nested_and_local_guards():
    old = """class Cart:
    def add(self, name, price, quantity=1):
        if price < 0 or quantity <= 0:
            raise ValueError("Invalid item")
        if name in self.items:
            old_price, old_quantity = self.items[name]
            if old_price != price:
                raise ValueError("Price mismatch")
            quantity += old_quantity
        self.items[name] = (price, quantity)

    def remove(self, name, quantity=1):
        if quantity <= 0:
            raise ValueError("Invalid quantity")
        price, current = self.items[name]
        if quantity > current:
            raise ValueError("Insufficient quantity")
        if quantity == current:
            del self.items[name]
        else:
            self.items[name] = (price, current - quantity)

    def total(self):
        return sum(p * q for p, q in self.items.values())
"""
    new = old.replace(
        '        if price < 0 or quantity <= 0:\n            raise ValueError("Invalid item")\n', ""
    )
    new = new.replace(
        '            if old_price != price:\n                raise ValueError("Price mismatch")\n',
        "",
    )
    new = new.replace(
        '        if quantity > current:\n            raise ValueError("Insufficient quantity")\n',
        "",
    )
    new = new.replace("def total(self):", "def total(self, discount=0):")
    expected = old.replace("def total(self):", "def total(self, discount=0):")
    assert restore_guards(old, new) == expected
    assert restore_guards(old, expected) == expected


def test_restore_required_assignment():
    from guardian.repair import restore_assignments

    old = 'def f(x):\n    y = x + 1\n    z = y * 2\n    return z\n'
    new = 'def f(x):\n    z = y * 2\n    return z + 3\n'
    expected = new.replace('    z =', '    y = x + 1\n    z =')
    assert restore_assignments(old, new) == expected
    assert restore_assignments(old, expected) == expected
    assert restore_assignments(old, new.replace('return z + 3', 'y = 4\n    return z')) != expected
    assert restore_assignments(old.replace('x + 1', 'compute(x)'), new) == new
