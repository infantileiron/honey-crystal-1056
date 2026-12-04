PROFILE = {
    "title": "松蜜仓·结晶批次复温分流",
    "direction": "Yeo–Johnson 特征变换",
    "summary": "松蜜仓的 8 人收货组按瓶底晶层分流入库批次。强偏态的晶粒尺寸常被当成异常，跨花源比较容易误判，复温筐还常为弱证据批次留位。本服务综合留样测项估计可逆结晶倾向，再给复温台和质检台发出分流单。",
    "workflow": [
        "06:55 导出 crystal_intake_W06.csv，区分既往盲评批次与当班待检。",
        "07:05 核对花源和显微散射记录，确认瓶底测试使用统一拍摄倍率。",
        "07:15 按供应批周隔离留出集，仅在训练批周拟合 Yeo–Johnson 变换。",
        "07:25 MH-01 预测偏向可逆结晶，入 65 千克当班模拟复温筐。",
        "07:30 MH-02 倾向持留质检，MH-03 有超出历史支持域的明显大晶粒。",
        "07:35 MH-04 的花源缺少历史参照，单独生成补样任务。",
        "07:45 值班主管核对筐内重量与复检证据后将同一版本分流单交给仓库和质检。",
    ],
    "method": "对晶粒尺寸、散射浊度、瓶底晶层比例与显微均匀度做 Yeo–Johnson 幂变换与标准化，再用协方差自动收缩的 LDA 区分盲评确认的两类。按供应批周留出并报告平衡准确率、Brier 分与训练组花源范围；置信度、证据范围和复温容量分别控制下游去向。",
    "fields": {
        "supply_week": "category", "floral": "category", "grain_um": "number",
        "scattering": "number", "layer_percent": "number", "uniformity": "number",
        "mass_kg": "number", "review_label": "optional_category",
    },
    "options": {
        "confidence_floor": "最小单类概率，范围 0.5–0.999，默认 0.72。",
        "basket_kg": "当班复温筐容量，正数，默认 65 千克。",
        "mode": "计算模式：full（默认重拟合）、recompute（沿用原模型与预测，仅重算评分）、refit（按新证据重拟模型并重排筐位）。",
        "prior_run_id": "recompute/refit 需指向同源底档上一次成功的计算。",
    },
}
