#include "quant/core/engine.hpp"

#include "test_framework.hpp"

#include <limits>

using namespace quant::core;

namespace {

class ThreeDayPortal : public IDataPortal {
public:
    std::vector<TradingDate> trading_dates(TradingDate, TradingDate) const override {
        return {20240102, 20240103, 20240104};
    }

    std::vector<MarketBar> bars(TradingDate date) const override {
        return {MarketBar{
            "fixture", date, AssetType::equity, Price::parse("10.0000"),
            Price::parse("10.1000"), Price::parse("9.9000"), Price::parse("10.0000"),
            Price::parse("10.0000"), 1'000'000, TradingStatus::trading,
            Price::parse("11.0000"), Price::parse("9.0000")
        }};
    }

    std::optional<MarketBar> previous_bar(const std::string&, TradingDate date) const override {
        return bars(date - 1).front();
    }

    std::vector<CorporateAction> corporate_actions(TradingDate) const override { return {}; }
};

class SuspendedSecondDayPortal final : public ThreeDayPortal {
public:
    std::vector<MarketBar> bars(TradingDate date) const override {
        auto result = ThreeDayPortal::bars(date);
        if (date == 20240103) {
            result.front().status = TradingStatus::suspended;
        }
        return result;
    }
};

class EnterThenExitStrategy final : public IStrategy {
public:
    TargetPortfolio on_after_close(const StrategyContext& context) override {
        if (context.current_date == 20240102) {
            return {{{"fixture", Weight::parse("1.0000000000")}}};
        }
        return {};
    }
};

}  // namespace

TEST_CASE("fixed point parsing multiplication and half-up rounding are exact") {
    REQUIRE(Money::parse("12.3400").raw() == 123400);
    REQUIRE(Money::parse("10.0000").multiply(Rate::parse("0.3333333333")).to_string()
            == "3.3333");
    REQUIRE(Money::parse("1.0000").multiply(Rate::parse("0.0000500000")).to_string()
            == "0.0001");
    REQUIRE_THROWS_AS(Money::parse("1.00001"), DomainError);
    REQUIRE_THROWS_AS(
        Money::from_raw(std::numeric_limits<std::int64_t>::max()) + Money::parse("0.0001"),
        DomainError
    );
    REQUIRE_THROWS_AS(
        Money{} - Money::from_raw(std::numeric_limits<std::int64_t>::min()),
        DomainError
    );
}

TEST_CASE("2024 fee schedule distinguishes equities and ETFs") {
    const FeeSchedule fees;
    const auto value = Money::parse("10000.0000");
    REQUIRE(commission_for(value, fees) == Money::parse("5.0000"));
    REQUIRE(stamp_tax_for(value, AssetType::equity, Side::sell, fees)
            == Money::parse("5.0000"));
    REQUIRE(transfer_fee_for(value, AssetType::equity, fees) == Money::parse("0.1000"));
    REQUIRE(stamp_tax_for(value, AssetType::etf, Side::sell, fees) == Money{});
    REQUIRE(transfer_fee_for(value, AssetType::etf, fees) == Money{});
}

TEST_CASE("ledger enforces T plus one and conserves cash and holdings") {
    AccountLedger ledger(Money::parse("10000.0000"));
    const Fill buy{
        "buy", "510300", Side::buy, 100, Price::parse("3.5000"),
        Money::parse("350.0000"), Money::parse("5.0000"), Money{}, Money{}, 20240102
    };
    ledger.book(buy);
    REQUIRE(ledger.position("510300").total == 100);
    REQUIRE(ledger.position("510300").sellable == 0);
    REQUIRE_THROWS_AS(
        ledger.book(Fill{
            "sell", "510300", Side::sell, 100, Price::parse("3.5000"),
            Money::parse("350.0000"), Money::parse("5.0000"), Money{}, Money{}, 20240102
        }),
        DomainError
    );
    ledger.release_t_plus_one();
    ledger.book(Fill{
        "sell", "510300", Side::sell, 100, Price::parse("3.6000"),
        Money::parse("360.0000"), Money::parse("5.0000"), Money{}, Money{}, 20240103
    });
    REQUIRE(ledger.position("510300").total == 0);
    REQUIRE(ledger.cash() == Money::parse("10000.0000"));
    Money cash_from_entries{};
    Quantity quantity_from_entries = 0;
    for (const auto& entry : ledger.entries()) {
        cash_from_entries += entry.cash_delta;
        quantity_from_entries += entry.quantity_delta;
    }
    REQUIRE(cash_from_entries == ledger.cash());
    REQUIRE(quantity_from_entries == 0);
}

TEST_CASE("matcher is conservative for status limits and previous-day liquidity") {
    DailyMatcher matcher;
    Order order{
        "o1", "510300", Side::buy, 1000, 0, 0, OrderStatus::pending, std::nullopt
    };
    MarketBar bar{
        "510300", 20240103, AssetType::etf, Price::parse("3.5000"),
        Price::parse("3.6000"), Price::parse("3.4000"), Price::parse("3.5500"),
        Price::parse("3.5500"), 10'000, TradingStatus::trading,
        Price::parse("3.8500"), Price::parse("3.1500")
    };
    auto previous = bar;
    previous.trade_date = 20240102;
    previous.volume = 2'000;
    REQUIRE(matcher.executable_quantity(order, bar, previous, Rate::parse("0.1000000000"))
            == 200);
    bar.status = TradingStatus::suspended;
    REQUIRE(matcher.executable_quantity(order, bar, previous, Rate::parse("1.0000000000"))
            == 0);
    bar.status = TradingStatus::trading;
    bar.open = *bar.upper_limit;
    try {
        static_cast<void>(matcher.executable_quantity(
            order, bar, previous, Rate::parse("1.0000000000")
        ));
        FAIL("Expected limit-up rejection.");
    } catch (const DomainError& error) {
        REQUIRE(error.code() == "LIMIT_UP_BUY_REJECTED");
    }
    order.side = Side::sell;
    bar.open = *bar.lower_limit;
    try {
        static_cast<void>(matcher.executable_quantity(
            order, bar, previous, Rate::parse("1.0000000000")
        ));
        FAIL("Expected limit-down rejection.");
    } catch (const DomainError& error) {
        REQUIRE(error.code() == "LIMIT_DOWN_SELL_REJECTED");
    }
    bar.open = Price::parse("3.5000");
    bar.status = TradingStatus::unknown;
    REQUIRE_THROWS_AS(
        matcher.executable_quantity(order, bar, previous, Rate::parse("1.0000000000")),
        DomainError
    );
}

TEST_CASE("matcher trades without price limits when snapshot lacks them") {
    DailyMatcher matcher;
    Order order{
        "o1", "510300", Side::buy, 1000, 0, 0, OrderStatus::pending, std::nullopt
    };
    MarketBar bar{
        "510300", 20240103, AssetType::etf, Price::parse("3.5000"),
        Price::parse("3.6000"), Price::parse("3.4000"), Price::parse("3.5500"),
        Price::parse("3.5500"), 10'000, TradingStatus::trading, std::nullopt, std::nullopt
    };
    auto previous = bar;
    previous.trade_date = 20240102;
    previous.volume = 2'000;
    REQUIRE(matcher.executable_quantity(order, bar, previous, Rate::parse("0.1000000000"))
            == 200);
    bar.status = TradingStatus::suspended;
    REQUIRE(matcher.executable_quantity(order, bar, previous, Rate::parse("1.0000000000"))
            == 0);
}

TEST_CASE("strategy context blocks future access and SMA requires strict crossover") {
    StrategyContext context;
    context.current_date = 20240131;
    context.adjusted_close_history["510300"] = std::vector<Price>(60, Price::parse("1.0000"));
    REQUIRE_THROWS_AS(context.history("510300", 20240201), DomainError);

    SmaTrendStrategy strategy("510300");
    REQUIRE(strategy.on_after_close(context).positions.empty());
    for (std::size_t index = 40; index < 60; ++index) {
        context.adjusted_close_history["510300"][index] = Price::parse("2.0000");
    }
    const auto target = strategy.on_after_close(context);
    REQUIRE(target.positions.size() == 1);
    REQUIRE(target.positions.front().weight == Weight::parse("1.0000000000"));
}

TEST_CASE("event loop executes close signal next open and releases T plus one before sell") {
    ThreeDayPortal portal;
    EnterThenExitStrategy strategy;
    BasicRiskManager risk;
    DailyMatcher matcher;
    PerformanceAnalyzer performance;
    BacktestApplicationService application(portal, strategy, risk, matcher, performance);
    BacktestRequest request;
    request.data_snapshot_id = "fixture-snapshot";
    request.universe = {"fixture"};
    request.start_date = 20240102;
    request.end_date = 20240104;
    request.initial_cash = Money::parse("10000.0000");
    request.max_participation_rate = Rate::parse("1.0000000000");

    const auto result = application.run(request);

    REQUIRE(result.fills.size() == 2);
    REQUIRE(result.fills[0].side == Side::buy);
    REQUIRE(result.fills[0].trade_date == 20240103);
    REQUIRE(result.fills[1].side == Side::sell);
    REQUIRE(result.fills[1].trade_date == 20240104);
    REQUIRE(result.daily_accounts.back().positions.at("fixture").total == 0);
    REQUIRE(result.target_portfolios.size() == 3);
    REQUIRE_FALSE(result.ledger_entries.empty());
    REQUIRE_FALSE(result.journal.empty());
}

TEST_CASE("a suspended pending order is cancelled when the close target changes") {
    SuspendedSecondDayPortal portal;
    EnterThenExitStrategy strategy;
    BasicRiskManager risk;
    DailyMatcher matcher;
    PerformanceAnalyzer performance;
    BacktestApplicationService application(portal, strategy, risk, matcher, performance);
    BacktestRequest request;
    request.data_snapshot_id = "fixture-snapshot";
    request.universe = {"fixture"};
    request.start_date = 20240102;
    request.end_date = 20240104;
    request.initial_cash = Money::parse("10000.0000");
    request.max_participation_rate = Rate::parse("1.0000000000");

    const auto result = application.run(request);

    REQUIRE(result.fills.empty());
    REQUIRE(result.orders.size() == 1);
    REQUIRE(result.orders.front().status == OrderStatus::cancelled);
    REQUIRE(result.orders.front().terminal_code == "TARGET_REBALANCED");
}
