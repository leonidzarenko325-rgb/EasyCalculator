import ast
import json
import math
import operator
import sys
import urllib.request
from datetime import datetime

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QFont, QIcon, QKeyEvent
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDoubleSpinBox, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget
)


# ============================================================
# CALCULATOR ENGINE
# ============================================================

class ExpressionError(Exception):
    pass


BINARY_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}

UNARY_OPERATORS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _factorial(value):
    if not isinstance(value, (int, float)) or not float(value).is_integer():
        raise ExpressionError("Factorial requires a whole number")

    value = int(value)

    if value < 0 or value > 170:
        raise ExpressionError("Factorial is out of range")

    return math.factorial(value)


def safe_calculate(expression: str, degrees: bool = True):
    expression = (
        expression.strip()
        .replace("×", "*")
        .replace("÷", "/")
        .replace("−", "-")
        .replace("^", "**")
        .replace("π", "pi")
    )

    if not expression or len(expression) > 256:
        raise ExpressionError("Invalid expression")

    def angle_in(value):
        return math.radians(value) if degrees else value

    def angle_out(value):
        return math.degrees(value) if degrees else value

    functions = {
        "sqrt": math.sqrt,
        "sin": lambda x: math.sin(angle_in(x)),
        "cos": lambda x: math.cos(angle_in(x)),
        "tan": lambda x: math.tan(angle_in(x)),
        "asin": lambda x: angle_out(math.asin(x)),
        "acos": lambda x: angle_out(math.acos(x)),
        "atan": lambda x: angle_out(math.atan(x)),
        "ln": math.log,
        "log": math.log10,
        "exp": math.exp,
        "abs": abs,
        "floor": math.floor,
        "ceil": math.ceil,
        "factorial": _factorial,
    }

    constants = {"pi": math.pi, "e": math.e}

    try:
        tree = ast.parse(expression, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise ExpressionError("Invalid expression")

    if len(list(ast.walk(tree))) > 120:
        raise ExpressionError("Expression is too complex")

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)

        if isinstance(node, ast.Constant):
            if type(node.value) not in (int, float):
                raise ExpressionError("Invalid number")

            value = node.value

            if not math.isfinite(value) or abs(value) > 1e100:
                raise ExpressionError("Number is too large")

            return value

        if isinstance(node, ast.Name):
            if node.id in constants:
                return constants[node.id]
            raise ExpressionError("Unknown constant")

        if isinstance(node, ast.UnaryOp):
            op_type = type(node.op)

            if op_type not in UNARY_OPERATORS:
                raise ExpressionError("Unsupported operator")

            return UNARY_OPERATORS[op_type](visit(node.operand))

        if isinstance(node, ast.BinOp):
            op_type = type(node.op)

            if op_type not in BINARY_OPERATORS:
                raise ExpressionError("Unsupported operator")

            left = visit(node.left)
            right = visit(node.right)

            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ExpressionError("Exponent is too large")

            try:
                result = BINARY_OPERATORS[op_type](left, right)
            except (ZeroDivisionError, OverflowError, ValueError):
                raise ExpressionError("Math error")

            if isinstance(result, complex):
                raise ExpressionError("Invalid result")

            if not math.isfinite(result) or abs(result) > 1e100:
                raise ExpressionError("Result is out of range")

            return result

        if isinstance(node, ast.Call):
            if (
                not isinstance(node.func, ast.Name)
                or node.func.id not in functions
            ):
                raise ExpressionError("Unsupported function")

            if node.keywords or len(node.args) != 1:
                raise ExpressionError("Invalid function arguments")

            try:
                result = functions[node.func.id](visit(node.args[0]))
            except (ValueError, OverflowError, ZeroDivisionError):
                raise ExpressionError("Math error")

            if isinstance(result, complex) or not math.isfinite(result):
                raise ExpressionError("Invalid result")

            if abs(result) > 1e100:
                raise ExpressionError("Result is out of range")

            return result

        raise ExpressionError("Unsupported expression")

    try:
        result = visit(tree)
    except ExpressionError:
        raise
    except (ArithmeticError, TypeError, ValueError):
        raise ExpressionError("Math error")

    if isinstance(result, complex) or not math.isfinite(result):
        raise ExpressionError("Invalid result")

    return result


def format_result(value):
    if isinstance(value, int):
        return str(value)

    if float(value).is_integer():
        return str(int(value))

    return f"{value:.12g}"


# ============================================================
# CURRENCY RATE WORKER
# ============================================================

class CurrencyRateWorker(QThread):
    rates_loaded = Signal(dict)
    loading_failed = Signal(str)

    API_URL = "https://open.er-api.com/v6/latest/USD"

    def run(self):
        try:
            request = urllib.request.Request(
                self.API_URL,
                headers={"User-Agent": "EasyCalculator/3.0"}
            )

            with urllib.request.urlopen(request, timeout=12) as response:
                data = json.loads(response.read().decode("utf-8"))

            if data.get("result") != "success":
                raise RuntimeError("Exchange-rate service returned an error")

            rates = data.get("rates")

            if not isinstance(rates, dict) or "USD" not in rates:
                raise RuntimeError("Invalid exchange-rate response")

            self.rates_loaded.emit({
                "rates": rates,
                "updated": data.get(
                    "time_last_update_utc",
                    "Unknown"
                )
            })

        except Exception as error:
            self.loading_failed.emit(str(error))


# ============================================================
# VISUAL STYLE
# ============================================================

APP_STYLE = """
QMainWindow {
    background: #11151c;
}

QWidget {
    color: #e8edf5;
    font-family: "Segoe UI";
    font-size: 10pt;
}

QFrame#calculatorPanel,
QFrame#historyPanel {
    background: #1b222d;
    border: 1px solid #2a3544;
    border-radius: 12px;
}

QLabel#appTitle {
    color: #f5f7fb;
    font-size: 23pt;
    font-weight: 700;
}

QLabel#subtitle,
QLabel#muted {
    color: #8e9bad;
    font-size: 9pt;
}

QLabel#sectionTitle {
    color: #f1f5fb;
    font-size: 12pt;
    font-weight: 650;
}

QLabel#expressionLabel {
    color: #91a0b5;
    font-size: 11pt;
}

QLabel#converterResult {
    color: #ffffff;
    font-size: 22pt;
    font-weight: 650;
    padding: 10px 0;
}

QLineEdit#display {
    background: #121923;
    border: 1px solid #344255;
    border-radius: 10px;
    padding: 14px 16px;
    color: #ffffff;
    font-size: 27pt;
    font-weight: 550;
    selection-background-color: #426da8;
}

QLineEdit#display:focus {
    border: 1px solid #5b8dcc;
    background: #141d29;
}

QPushButton {
    background: #293443;
    border: 1px solid #354458;
    border-radius: 9px;
    color: #edf2f8;
    min-height: 42px;
    font-size: 14pt;
    font-weight: 550;
    padding: 2px 8px;
}

QPushButton:hover {
    background: #35465b;
    border-color: #536b88;
}

QPushButton:pressed {
    background: #202b39;
    border-color: #40536b;
}

QPushButton[buttonType="number"] {
    background: #252e3b;
    border-color: #303d4e;
    color: #f4f6fa;
}

QPushButton[buttonType="number"]:hover {
    background: #303d4e;
}

QPushButton[buttonType="operator"] {
    background: #2b3b50;
    border-color: #3b526e;
    color: #c9def8;
}

QPushButton[buttonType="special"] {
    background: #252d39;
    border-color: #303b4b;
    color: #b9c5d5;
}

QPushButton[buttonType="function"] {
    background: #202f40;
    border-color: #30445b;
    color: #c8dcf4;
    font-size: 11pt;
}

QPushButton[buttonType="equals"] {
    background: #4779b8;
    border-color: #4779b8;
    color: white;
    font-size: 18pt;
    font-weight: 700;
}

QPushButton[buttonType="equals"]:hover {
    background: #5689ca;
    border-color: #6797d2;
}

QPushButton#modeButton,
QPushButton#angleButton,
QPushButton#converterButton {
    min-height: 34px;
    padding: 0 14px;
    font-size: 9pt;
    border-radius: 7px;
}

QPushButton#modeButton,
QPushButton#converterButton {
    background: #2b4260;
    border-color: #3b5b82;
    color: #e3efff;
}

QPushButton#modeButton:hover,
QPushButton#converterButton:hover {
    background: #365579;
}

QPushButton#angleButton {
    background: #293443;
    border-color: #354458;
}

QPushButton#clearHistoryButton {
    min-height: 30px;
    border: 1px solid transparent;
    background: transparent;
    color: #9eacbe;
    font-size: 9pt;
    padding: 0 9px;
}

QPushButton#clearHistoryButton:hover {
    background: #2b3543;
    border-color: #354458;
    color: #ffffff;
}

QListWidget {
    background: transparent;
    border: none;
    outline: none;
    padding: 3px;
}

QListWidget::item {
    background: #222c39;
    border: 1px solid #2e3b4c;
    border-radius: 8px;
    padding: 12px 10px;
    margin-bottom: 7px;
}

QListWidget::item:hover {
    background: #2b394a;
    border-color: #40546c;
}

QListWidget::item:selected {
    background: #304968;
    border-color: #5279a8;
}

QComboBox,
QDoubleSpinBox {
    background: #121923;
    border: 1px solid #344255;
    border-radius: 8px;
    padding: 9px 10px;
    color: #ffffff;
    min-height: 28px;
}

QComboBox QAbstractItemView {
    background: #202a37;
    color: #ffffff;
    selection-background-color: #426da8;
    border: 1px solid #435873;
}

QStatusBar {
    color: #8e9bad;
    background: #11151c;
    border-top: 1px solid #252e3a;
}

QScrollArea {
    border: none;
    background: transparent;
}

QScrollBar:vertical {
    background: transparent;
    width: 9px;
    margin: 3px;
}

QScrollBar::handle:vertical {
    background: #3a485a;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #526984;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
}
"""


# ============================================================
# CURRENCY CONVERTER
# ============================================================

class CurrencyConverter(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowTitle("Currency converter")
        self.setMinimumWidth(440)
        self.setStyleSheet(APP_STYLE)

        self.rates = None
        self.updated_text = "Not loaded"
        self.worker = None

        self.setup_ui()
        self.load_rates()

    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 22)
        root.setSpacing(14)

        title = QLabel("Currency converter")
        title.setObjectName("sectionTitle")
        root.addWidget(title)

        description = QLabel(
            "Convert currencies using the latest available exchange rates."
        )
        description.setObjectName("muted")
        description.setWordWrap(True)
        root.addWidget(description)

        root.addWidget(QLabel("Amount"))

        self.amount_input = QDoubleSpinBox()
        self.amount_input.setRange(0, 1_000_000_000_000)
        self.amount_input.setDecimals(4)
        self.amount_input.setValue(100)
        self.amount_input.valueChanged.connect(self.update_conversion)
        root.addWidget(self.amount_input)

        currencies = QHBoxLayout()

        source_layout = QVBoxLayout()
        source_layout.addWidget(QLabel("From"))

        self.source_currency = QComboBox()
        source_layout.addWidget(self.source_currency)

        target_layout = QVBoxLayout()
        target_layout.addWidget(QLabel("To"))

        self.target_currency = QComboBox()
        target_layout.addWidget(self.target_currency)

        currencies.addLayout(source_layout, 1)

        self.swap_button = QPushButton("⇄")
        self.swap_button.setFixedWidth(48)
        self.swap_button.setToolTip("Swap currencies")
        self.swap_button.clicked.connect(self.swap_currencies)
        currencies.addWidget(
            self.swap_button,
            0,
            Qt.AlignmentFlag.AlignBottom
        )

        currencies.addLayout(target_layout, 1)
        root.addLayout(currencies)

        self.result_label = QLabel("Loading exchange rates…")
        self.result_label.setObjectName("converterResult")
        self.result_label.setWordWrap(True)
        root.addWidget(self.result_label)

        self.rate_label = QLabel("Please wait…")
        self.rate_label.setObjectName("muted")
        self.rate_label.setWordWrap(True)
        root.addWidget(self.rate_label)

        buttons = QHBoxLayout()
        buttons.addStretch()

        self.refresh_button = QPushButton("Refresh rates")
        self.refresh_button.clicked.connect(self.load_rates)
        buttons.addWidget(self.refresh_button)

        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        buttons.addWidget(close_button)

        root.addLayout(buttons)

        self.source_currency.addItems(["RUB", "USD", "EUR", "GBP", "CNY"])
        self.target_currency.addItems(["RUB", "USD", "EUR", "GBP", "CNY"])
        self.target_currency.setCurrentText("USD")

        self.source_currency.currentTextChanged.connect(
            self.update_conversion
        )
        self.target_currency.currentTextChanged.connect(
            self.update_conversion
        )

    def load_rates(self):
        if self.worker is not None and self.worker.isRunning():
            return

        self.refresh_button.setEnabled(False)
        self.rate_label.setText("Downloading exchange rates…")

        self.worker = CurrencyRateWorker(self)
        self.worker.rates_loaded.connect(self.on_rates_loaded)
        self.worker.loading_failed.connect(self.on_rates_failed)
        self.worker.finished.connect(
            lambda: self.refresh_button.setEnabled(True)
        )
        self.worker.start()

    def on_rates_loaded(self, data):
        self.rates = data["rates"]
        self.updated_text = data["updated"]

        available = sorted(self.rates.keys())

        source = self.source_currency.currentText()
        target = self.target_currency.currentText()

        self.source_currency.blockSignals(True)
        self.target_currency.blockSignals(True)

        self.source_currency.clear()
        self.target_currency.clear()

        self.source_currency.addItems(available)
        self.target_currency.addItems(available)

        self.source_currency.setCurrentText(
            source if source in available else "RUB"
        )
        self.target_currency.setCurrentText(
            target if target in available else "USD"
        )

        self.source_currency.blockSignals(False)
        self.target_currency.blockSignals(False)

        self.update_conversion()

    def on_rates_failed(self, message):
        self.rate_label.setText(
            "Could not download exchange rates. "
            "Check your internet connection and try again.\n" + message
        )
        self.result_label.setText("Rates unavailable")

    def update_conversion(self, *_):
        if not self.rates:
            return

        source = self.source_currency.currentText()
        target = self.target_currency.currentText()

        if source not in self.rates or target not in self.rates:
            return

        amount = self.amount_input.value()

        try:
            result = (
                amount / self.rates[source] * self.rates[target]
            )

            one_unit = self.rates[target] / self.rates[source]

            result_text = f"{result:,.4f}".rstrip("0").rstrip(".")

            self.result_label.setText(
                f"{result_text} {target}"
            )

            self.rate_label.setText(
                f"1 {source} = {one_unit:.6g} {target}\n"
                f"Last update: {self.updated_text}"
            )

        except (KeyError, ZeroDivisionError, TypeError):
            self.result_label.setText("Conversion unavailable")

    def swap_currencies(self):
        source = self.source_currency.currentText()
        target = self.target_currency.currentText()

        self.source_currency.setCurrentText(target)
        self.target_currency.setCurrentText(source)

        self.update_conversion()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.wait()
        super().closeEvent(event)


# ============================================================
# MAIN WINDOW
# ============================================================

class EasyCalculator(QMainWindow):

    STANDARD_BUTTONS = [
        ("C", "clear", 0, 0, "special"),
        ("⌫", "back", 0, 1, "special"),
        ("(", "(", 0, 2, "operator"),
        (")", ")", 0, 3, "operator"),
        ("÷", "÷", 0, 4, "operator"),

        ("7", "7", 1, 0, "number"),
        ("8", "8", 1, 1, "number"),
        ("9", "9", 1, 2, "number"),
        ("%", "percent", 1, 3, "special"),
        ("×", "×", 1, 4, "operator"),

        ("4", "4", 2, 0, "number"),
        ("5", "5", 2, 1, "number"),
        ("6", "6", 2, 2, "number"),
        ("±", "sign", 2, 3, "special"),
        ("−", "-", 2, 4, "operator"),

        ("1", "1", 3, 0, "number"),
        ("2", "2", 3, 1, "number"),
        ("3", "3", 3, 2, "number"),
        ("0", "0", 3, 3, "number"),
        ("+", "+", 3, 4, "operator"),

        (".", ".", 4, 0, "number"),
    ]

    SCIENTIFIC_BUTTONS = [
        ("sin", "sin(", 0, 0, "function"),
        ("cos", "cos(", 0, 1, "function"),
        ("tan", "tan(", 0, 2, "function"),
        ("√", "sqrt(", 0, 3, "function"),
        ("x²", "**2", 0, 4, "function"),

        ("asin", "asin(", 1, 0, "function"),
        ("acos", "acos(", 1, 1, "function"),
        ("atan", "atan(", 1, 2, "function"),
        ("ln", "ln(", 1, 3, "function"),
        ("log", "log(", 1, 4, "function"),

        ("π", "pi", 2, 0, "function"),
        ("e", "e", 2, 1, "function"),
        ("xʸ", "^", 2, 2, "function"),
        ("1/x", "1/(", 2, 3, "function"),
        ("n!", "factorial(", 2, 4, "function"),
    ]

    BINARY_SYMBOLS = {"+", "-", "×", "÷", "^"}

    def __init__(self):
        super().__init__()

        self.setWindowTitle("Easy Calculator 3.0")
        self.setMinimumSize(820, 620)
        self.resize(1020, 720)

        self.just_calculated = False
        self.scientific_mode = False
        self.degrees_mode = True

        self.setStyleSheet(APP_STYLE)

        self.setup_ui()
        self.setup_shortcuts()

    # --------------------------------------------------------
    # INTERFACE
    # --------------------------------------------------------

    def setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(17)

        header = QHBoxLayout()

        title_layout = QVBoxLayout()
        title_layout.setSpacing(2)

        title = QLabel("Easy Calculator")
        title.setObjectName("appTitle")

        subtitle = QLabel("A practical calculator for everyday work")
        subtitle.setObjectName("subtitle")

        title_layout.addWidget(title)
        title_layout.addWidget(subtitle)

        header.addLayout(title_layout)
        header.addStretch()

        self.converter_button = QPushButton("Currency converter")
        self.converter_button.setObjectName("converterButton")
        self.converter_button.clicked.connect(self.open_converter)
        header.addWidget(self.converter_button)

        self.mode_button = QPushButton("Scientific mode")
        self.mode_button.setObjectName("modeButton")
        self.mode_button.clicked.connect(self.toggle_mode)
        header.addWidget(self.mode_button)

        version = QLabel("3.0")
        version.setStyleSheet(
            "color:#aeb8c7; padding:5px 8px; "
            "border:1px solid #3a424f; "
            "border-radius:6px; font-size:9pt;"
        )
        header.addWidget(version)

        root.addLayout(header)

        content = QHBoxLayout()
        content.setSpacing(17)

        self.calculator_panel = QFrame()
        self.calculator_panel.setObjectName("calculatorPanel")

        calculator_layout = QVBoxLayout(self.calculator_panel)
        calculator_layout.setContentsMargins(19, 18, 19, 19)
        calculator_layout.setSpacing(13)

        mode_row = QHBoxLayout()

        self.mode_label = QLabel("STANDARD")
        self.mode_label.setStyleSheet(
            "color:#a9bad0; font-size:9pt; "
            "font-weight:650; letter-spacing:1px;"
        )

        mode_row.addWidget(self.mode_label)
        mode_row.addStretch()

        self.angle_button = QPushButton("DEG")
        self.angle_button.setObjectName("angleButton")
        self.angle_button.clicked.connect(self.toggle_angle_mode)
        self.angle_button.hide()

        mode_row.addWidget(self.angle_button)
        calculator_layout.addLayout(mode_row)

        self.expression_label = QLabel("")
        self.expression_label.setObjectName("expressionLabel")
        self.expression_label.setAlignment(
            Qt.AlignmentFlag.AlignRight |
            Qt.AlignmentFlag.AlignVCenter
        )

        calculator_layout.addWidget(self.expression_label)

        self.display = QLineEdit()
        self.display.setObjectName("display")
        self.display.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.display.setPlaceholderText("0")
        self.display.setClearButtonEnabled(False)

        calculator_layout.addWidget(self.display)

        # Scroll area prevents scientific buttons from overlapping.
        self.grid_scroll = QScrollArea()
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.grid_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.grid_scroll.setMinimumHeight(250)

        self.grid_container = QWidget()
        self.button_grid = QGridLayout(self.grid_container)
        self.button_grid.setContentsMargins(0, 0, 0, 0)
        self.button_grid.setSpacing(9)

        for column in range(5):
            self.button_grid.setColumnStretch(column, 1)

        self.grid_scroll.setWidget(self.grid_container)
        calculator_layout.addWidget(self.grid_scroll, 1)

        self.rebuild_buttons()

        content.addWidget(self.calculator_panel, 3)

        history_panel = QFrame()
        history_panel.setObjectName("historyPanel")
        history_panel.setMinimumWidth(210)
        history_panel.setMaximumWidth(280)

        history_layout = QVBoxLayout(history_panel)
        history_layout.setContentsMargins(16, 18, 16, 16)
        history_layout.setSpacing(12)

        history_header = QHBoxLayout()

        history_title = QLabel("History")
        history_title.setObjectName("sectionTitle")

        clear_history = QPushButton("Clear")
        clear_history.setObjectName("clearHistoryButton")
        clear_history.clicked.connect(self.clear_history)

        history_header.addWidget(history_title)
        history_header.addStretch()
        history_header.addWidget(clear_history)

        history_layout.addLayout(history_header)

        self.history_list = QListWidget()
        self.history_list.itemClicked.connect(self.restore_history)
        history_layout.addWidget(self.history_list)

        hint = QLabel("Select a result to use it again")
        hint.setObjectName("muted")
        hint.setWordWrap(True)

        history_layout.addWidget(hint)

        content.addWidget(history_panel, 1)
        root.addLayout(content, 1)

        self.statusBar().showMessage(
            "Ready  •  Enter: calculate  •  Esc: clear  •  ^: power"
        )

    # --------------------------------------------------------
    # BUTTONS
    # --------------------------------------------------------

    def rebuild_buttons(self):
        while self.button_grid.count():
            item = self.button_grid.takeAt(0)
            widget = item.widget()

            if widget is not None:
                widget.deleteLater()

        buttons = list(self.STANDARD_BUTTONS)

        if self.scientific_mode:
            buttons.extend(self.SCIENTIFIC_BUTTONS)

        for label, action, row, column, button_type in buttons:
            button = QPushButton(label)
            button.setProperty("buttonType", button_type)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Expanding
            )

            button.clicked.connect(
                lambda checked=False, a=action: self.handle_button(a)
            )

            grid_row = row

            if self.scientific_mode and button_type == "function":
                grid_row += 5

            self.button_grid.addWidget(button, grid_row, column)

        equals = QPushButton("=")
        equals.setProperty("buttonType", "equals")
        equals.setCursor(Qt.CursorShape.PointingHandCursor)
        equals.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding
        )
        equals.clicked.connect(self.calculate)

        self.button_grid.addWidget(equals, 4, 1, 1, 4)

        row_count = 8 if self.scientific_mode else 5

        for row in range(row_count):
            self.button_grid.setRowStretch(row, 1)

    # --------------------------------------------------------
    # SHORTCUTS
    # --------------------------------------------------------

    def setup_shortcuts(self):
        self.display.returnPressed.connect(self.calculate)
        self.display.textChanged.connect(self.update_expression_preview)
        self.display.setFocus()

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
            return

        if event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter
        ):
            self.calculate()
            return

        super().keyPressEvent(event)

    # --------------------------------------------------------
    # MODES
    # --------------------------------------------------------

    def toggle_mode(self):
        self.scientific_mode = not self.scientific_mode

        self.mode_button.setText(
            "Standard mode"
            if self.scientific_mode
            else "Scientific mode"
        )

        self.mode_label.setText(
            "SCIENTIFIC"
            if self.scientific_mode
            else "STANDARD"
        )

        self.angle_button.setVisible(self.scientific_mode)

        self.rebuild_buttons()

        self.statusBar().showMessage(
            "Scientific functions enabled"
            if self.scientific_mode
            else "Standard calculator"
        )

        self.display.setFocus()

    def toggle_angle_mode(self):
        self.degrees_mode = not self.degrees_mode

        self.angle_button.setText(
            "DEG" if self.degrees_mode else "RAD"
        )

        self.statusBar().showMessage(
            "Angles are in degrees"
            if self.degrees_mode
            else "Angles are in radians"
        )

        self.display.setFocus()

    # --------------------------------------------------------
    # INPUT
    # --------------------------------------------------------

    def handle_button(self, action):
        if action == "clear":
            self.clear()
            return

        if action == "back":
            self.display.backspace()
            self.just_calculated = False
            self.display.setFocus()
            return

        if action == "percent":
            self.apply_percent()
            return

        if action == "sign":
            self.change_sign()
            return

        if self.just_calculated:
            if action not in {"+", "-", "×", "÷", "^"}:
                self.display.clear()

            self.just_calculated = False

        self.insert_expression_text(action)
        self.display.setFocus()

    def insert_expression_text(self, text):
        current = self.display.text()
        cursor = self.display.cursorPosition()
        selected_length = len(self.display.selectedText())

        if selected_length:
            current = (
                current[:cursor] +
                current[cursor + selected_length:]
            )

        if text in self.BINARY_SYMBOLS:
            before = current[:cursor]
            after = current[cursor:]

            # Unary minus is allowed at the beginning and after an operator.
            if text == "-" and (
                not before or before[-1] in "+-×÷^("
            ):
                pass

            elif before and before[-1] in self.BINARY_SYMBOLS:
                before = before[:-1]
                cursor -= 1

            elif not before and text != "-":
                return

            current = before + text + after
            new_cursor = cursor + len(text)

        else:
            current = current[:cursor] + text + current[cursor:]
            new_cursor = cursor + len(text)

        self.display.setText(current)
        self.display.setCursorPosition(
            max(0, min(new_cursor, len(current)))
        )

    # --------------------------------------------------------
    # CALCULATIONS
    # --------------------------------------------------------

    def calculate(self):
        current = self.display.text().strip()

        if not current:
            return

        try:
            result = safe_calculate(
                current,
                self.degrees_mode
            )

            formatted = format_result(result)

            self.add_history(current, formatted)

            self.expression_label.setText(current + " =")
            self.display.setText(formatted)

            self.just_calculated = True

            self.statusBar().showMessage("Calculation completed")

        except ExpressionError as error:
            self.expression_label.setText(current)
            self.display.setText("Error")
            self.just_calculated = True

            self.statusBar().showMessage(str(error))

        self.display.setFocus()

    def apply_percent(self):
        current = self.display.text().strip()

        if not current:
            return

        try:
            result = safe_calculate(
                current,
                self.degrees_mode
            ) / 100

            self.expression_label.setText(current + " %")
            self.display.setText(format_result(result))
            self.just_calculated = True

        except ExpressionError:
            self.display.setText("Error")
            self.just_calculated = True

        self.display.setFocus()

    def change_sign(self):
        current = self.display.text().strip()

        if not current:
            return

        try:
            result = -safe_calculate(
                current,
                self.degrees_mode
            )

            self.expression_label.setText("-(" + current + ")")
            self.display.setText(format_result(result))
            self.just_calculated = True

        except ExpressionError:
            self.display.setText("Error")
            self.just_calculated = True

        self.display.setFocus()

    # --------------------------------------------------------
    # CURRENCY CONVERTER
    # --------------------------------------------------------

    def open_converter(self):
        dialog = CurrencyConverter(self)
        dialog.exec()
        self.display.setFocus()

    # --------------------------------------------------------
    # HISTORY
    # --------------------------------------------------------

    def add_history(self, expression, result):
        timestamp = datetime.now().strftime("%H:%M")

        item = QListWidgetItem(
            f"{expression}\n= {result}    •    {timestamp}"
        )

        item.setData(
            Qt.ItemDataRole.UserRole,
            (expression, result)
        )

        self.history_list.insertItem(0, item)

    def restore_history(self, item):
        data = item.data(Qt.ItemDataRole.UserRole)

        if data:
            expression, result = data

            self.expression_label.setText(expression + " =")
            self.display.setText(result)
            self.just_calculated = True

        self.display.setFocus()

    def clear_history(self):
        self.history_list.clear()
        self.statusBar().showMessage("History cleared")

    # --------------------------------------------------------
    # DISPLAY
    # --------------------------------------------------------

    def update_expression_preview(self, _text):
        if not self.just_calculated:
            self.expression_label.clear()

    def clear(self):
        self.display.clear()
        self.expression_label.clear()
        self.just_calculated = False
        self.display.setFocus()


# ============================================================
# APPLICATION ENTRY POINT
# ============================================================

def main():
    app = QApplication(sys.argv)

    app.setWindowIcon(QIcon("icon.ico"))
    app.setApplicationName("Easy Calculator")
    app.setOrganizationName("Easy Calculator")
    app.setFont(QFont("Segoe UI", 10))

    window = EasyCalculator()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()