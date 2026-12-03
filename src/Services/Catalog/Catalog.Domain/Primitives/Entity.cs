namespace Catalog.Domain.Primitives;

/// <summary>
/// Base class for all entities.
/// Collects Domain Events and manages entity identity.
/// </summary>
public abstract class Entity<TId>
{
    private readonly List<IDomainEvent> _domainEvents = [];

    protected Entity(TId id)
    {
        Id = id;
    }

    // Parameterless constructor for EF Core
    protected Entity() { }

    public TId Id { get; private set; }

    public IReadOnlyCollection<IDomainEvent> DomainEvents => _domainEvents.AsReadOnly();

    protected void RaiseDomainEvent(IDomainEvent domainEvent)
    {
        _domainEvents.Add(domainEvent);
    }

    public void ClearDomainEvents()
    {
        _domainEvents.Clear();
    }
}

public abstract class Entity : Entity<Guid>
{
    protected Entity(Guid id) : base(id) { }
    protected Entity() { }
}
