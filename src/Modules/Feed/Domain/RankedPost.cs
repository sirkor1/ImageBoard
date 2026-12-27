namespace ImageBoard.Modules.Feed.Domain;

internal readonly record struct RankedPost(Guid Id, DateTimeOffset PublishedAt, long Score, long Denominator)
{
    internal static RankedPost Calculate(Guid id, DateTimeOffset publishedAt, long score, DateTimeOffset now)
    {
        var age = Math.Max(0, (now - publishedAt).Ticks);
        return new(id, publishedAt, score, 2 * TimeSpan.TicksPerHour + age);
    }

    internal static int CompareDescending(RankedPost left, RankedPost right)
    {
        // Сравниваем дроби без округления часов. Произведение двух long помещается в Int128.
        // У нулевых и отрицательных сумм нет поправки на возраст.
        var byRank = left.Score > 0 && right.Score > 0
            ? ((Int128)right.Score * left.Denominator).CompareTo((Int128)left.Score * right.Denominator)
            : right.Score.CompareTo(left.Score);
        if (byRank != 0) return byRank;

        var byDate = right.PublishedAt.CompareTo(left.PublishedAt);
        return byDate != 0 ? byDate : right.Id.CompareTo(left.Id);
    }
}
