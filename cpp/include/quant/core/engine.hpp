#pragma once

#include "quant/core/domain.hpp"

#include <map>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace quant::core {

struct StrategyContext {
    TradingDate current_date{};
    Money total_equity{};
    std::map<std::string, std::vector<Price>> adjusted_close_history;

    [[nodiscard]] std::span<const Price> history(
        const std::string& instrument_id, std::optional<TradingDate> requested_date = std::nullopt
    ) const;
};

class IDataPortal {
public:
    virtual ~IDataPortal() = default;
    [[nodiscard]] virtual std::vector<TradingDate> trading_dates(
        TradingDate start, TradingDate end
    ) const = 0;
    [[nodiscard]] virtual std::vector<MarketBar> bars(TradingDate date) const = 0;
    [[nodiscard]] virtual std::optional<MarketBar> previous_bar(
        const std::string& instrument_id, TradingDate date
    ) const = 0;
    [[nodiscard]] virtual std::vector<CorporateAction> corporate_actions(
        TradingDate date
    ) const = 0;
};

class IStrategy {
public:
    virtual ~IStrategy() = default;
    [[nodiscard]] virtual TargetPortfolio on_after_close(const StrategyContext& context) = 0;
};

class IRiskManager {
public:
    virtual ~IRiskManager() = default;
    virtual void validate(const TargetPortfolio& target) const = 0;
};

class IMatcher {
public:
    virtual ~IMatcher() = default;
    [[nodiscard]] virtual Quantity executable_quantity(
        const Order& order, const MarketBar& bar, const std::optional<MarketBar>& previous_bar,
        Rate participation_rate
    ) const = 0;
};

class IAccountLedger {
public:
    virtual ~IAccountLedger() = default;
    virtual void release_t_plus_one() = 0;
    virtual void apply(const CorporateAction& action) = 0;
    virtual void book(const Fill& fill) = 0;
    [[nodiscard]] virtual Money cash() const = 0;
    [[nodiscard]] virtual Position position(const std::string& instrument_id) const = 0;
    [[nodiscard]] virtual std::span<const LedgerEntry> entries() const = 0;
    [[nodiscard]] virtual AccountSnapshot mark_to_market(
        TradingDate date, const std::vector<MarketBar>& bars
    ) const = 0;
};

class IPerformanceAnalyzer {
public:
    virtual ~IPerformanceAnalyzer() = default;
    [[nodiscard]] virtual PerformanceMetrics analyze(
        std::span<const AccountSnapshot> accounts, std::span<const Fill> fills,
        std::size_t rejection_count, std::size_t order_count, Money initial_cash
    ) const = 0;
};

class BasicRiskManager final : public IRiskManager {
public:
    void validate(const TargetPortfolio& target) const override;
};

class DailyMatcher final : public IMatcher {
public:
    [[nodiscard]] Quantity executable_quantity(
        const Order& order, const MarketBar& bar, const std::optional<MarketBar>& previous_bar,
        Rate participation_rate
    ) const override;
};

class AccountLedger final : public IAccountLedger {
public:
    explicit AccountLedger(Money initial_cash);
    AccountLedger(Money initial_cash, const std::map<std::string, Position>& initial_positions);
    void release_t_plus_one() override;
    void apply(const CorporateAction& action) override;
    void book(const Fill& fill) override;
    [[nodiscard]] Money cash() const override;
    [[nodiscard]] Position position(const std::string& instrument_id) const override;
    [[nodiscard]] std::span<const LedgerEntry> entries() const override;
    [[nodiscard]] AccountSnapshot mark_to_market(
        TradingDate date, const std::vector<MarketBar>& bars
    ) const override;

private:
    Money cash_{};
    std::map<std::string, Position> positions_;
    std::vector<LedgerEntry> entries_;
};

class PerformanceAnalyzer final : public IPerformanceAnalyzer {
public:
    [[nodiscard]] PerformanceMetrics analyze(
        std::span<const AccountSnapshot> accounts, std::span<const Fill> fills,
        std::size_t rejection_count, std::size_t order_count, Money initial_cash
    ) const override;
};

class SmaTrendStrategy final : public IStrategy {
public:
    explicit SmaTrendStrategy(std::string instrument_id, std::size_t short_window = 20,
                              std::size_t long_window = 60);
    [[nodiscard]] TargetPortfolio on_after_close(const StrategyContext& context) override;

private:
    std::string instrument_id_;
    std::size_t short_window_;
    std::size_t long_window_;
};

struct BacktestProgress final {
    std::size_t completed_days{};
    std::size_t total_days{};
    TradingDate trading_date{};
    std::string phase{"daily_snapshot"};
};

class IProgressObserver {
public:
    virtual ~IProgressObserver() = default;
    virtual void on_progress(const BacktestProgress& progress) = 0;
};

class BacktestApplicationService final {
public:
    BacktestApplicationService(IDataPortal& portal, IStrategy& strategy,
                               IRiskManager& risk_manager, IMatcher& matcher,
                               IPerformanceAnalyzer& performance);
    BacktestApplicationService(IDataPortal& portal, IStrategy& strategy,
                               IRiskManager& risk_manager, IMatcher& matcher,
                               IPerformanceAnalyzer& performance,
                               IProgressObserver* progress_observer);

    [[nodiscard]] BacktestResult run(const BacktestRequest& request) const;

private:
    IDataPortal& portal_;
    IStrategy& strategy_;
    IRiskManager& risk_manager_;
    IMatcher& matcher_;
    IPerformanceAnalyzer& performance_;
    IProgressObserver* progress_observer_;
};

[[nodiscard]] Money commission_for(Money value, const FeeSchedule& schedule);
[[nodiscard]] Money stamp_tax_for(Money value, AssetType asset_type, Side side,
                                  const FeeSchedule& schedule);
[[nodiscard]] Money transfer_fee_for(Money value, AssetType asset_type,
                                     const FeeSchedule& schedule);

}  // namespace quant::core
